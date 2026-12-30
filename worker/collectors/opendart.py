"""OpenDART 클라이언트: 고유번호 목록, 공시 목록, 재무제표 원본(XBRL), 공시 본문.

- 응답 원본을 그대로 저장하고, 저장된 원본이 있으면 다시 호출하지 않는다.
- 하루 호출 수를 파일에 기록해 여러 번 실행해도 한도를 함께 지킨다.
- 인증키는 요청 주소에 들어가므로 오류 메시지와 로그에 주소를 남기지 않는다.
"""

import hashlib
import io
import json
import logging
import os
import re
import tempfile
import threading
import time
import zipfile
import zlib
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import Self

import httpx
from lxml import etree

BASE_URL = "https://opendart.fss.or.kr/api"
KST = timezone(timedelta(hours=9))

# 안내된 한도는 "일반적으로 20,000건 이상"이다. 다른 곳에서 같은 키를 쓸 여유를 남긴다.
DEFAULT_DAILY_LIMIT = 18_000
DEFAULT_MIN_INTERVAL = 0.2
MAX_ATTEMPTS = 4

# httpx는 INFO 로그에 인증키가 든 주소 전체를 남긴다.
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


class ReportCode(StrEnum):
    Q1 = "11013"
    HALF = "11012"
    Q3 = "11014"
    ANNUAL = "11011"


class DartError(Exception):
    """OpenDART가 오류를 돌려줬거나 호출하지 못했다."""

    def __init__(self, status: str, message: str) -> None:
        super().__init__(f"OpenDART 오류 {status}: {message}")
        self.status = status


class DartNotFoundError(DartError):
    """조회된 데이터나 파일이 없다 (013, 014)."""


class DartQuotaError(DartError):
    """호출 한도를 넘었다 (020 또는 자체 한도)."""


@dataclass(frozen=True, slots=True)
class Corp:
    corp_code: str
    name: str
    # 상장사가 아니면 None.
    stock_code: str | None
    modified: str


@dataclass(frozen=True, slots=True)
class Filing:
    rcept_no: str
    corp_code: str
    corp_name: str
    report_name: str
    received: str
    remark: str
    # 상장된 적이 없는 회사면 None. 상장폐지된 회사는 코드가 남아 있다.
    stock_code: str | None = None

    @property
    def is_correction(self) -> bool:
        """정정공시는 보고서 이름 앞에 [기재정정] 같은 말머리가 붙는다."""
        return bool(re.match(r"\s*\[[^\]]*정정[^\]]*\]", self.report_name))


class OpenDartClient:
    def __init__(
        self,
        api_key: str,
        cache_dir: Path,
        *,
        http: httpx.Client | None = None,
        daily_limit: int = DEFAULT_DAILY_LIMIT,
        min_interval: float = DEFAULT_MIN_INTERVAL,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if not re.fullmatch(r"[0-9A-Za-z]{40}", api_key):
            raise ValueError("OpenDART 인증키는 영문·숫자 40자리여야 한다")
        self._api_key = api_key
        self._cache_dir = cache_dir
        self._http = http or httpx.Client(timeout=httpx.Timeout(60, connect=10))
        self._daily_limit = daily_limit
        self._min_interval = min_interval
        self._sleep = sleep
        self._now = now
        self._last_call: float | None = None
        # 여러 스레드가 한 클라이언트를 함께 쓸 때 호출 수와 간격을 지킨다.
        self._lock = threading.Lock()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._http.close()

    # ── 공개 API ──────────────────────────────────────────────

    def corp_codes(self) -> tuple[Corp, ...]:
        """전체 회사의 고유번호. 매일 바뀔 수 있어 하루 단위로 저장한다."""
        path = self._cache_dir / "corp_code" / f"{self._today():%Y%m%d}.zip"
        content = self._cached_zip(path, "corpCode.xml", {})
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            root = _parse_xml(archive.read(archive.namelist()[0]))
        return tuple(
            Corp(
                corp_code=(item.findtext("corp_code") or "").strip(),
                name=(item.findtext("corp_name") or "").strip(),
                stock_code=(item.findtext("stock_code") or "").strip() or None,
                modified=(item.findtext("modify_date") or "").strip(),
            )
            for item in root.iter("list")
        )

    def filings(
        self,
        begin: date,
        end: date,
        *,
        corp_code: str | None = None,
        detail_type: str | None = None,
        only_latest: bool = False,
    ) -> Iterator[Filing]:
        """접수일 기간의 공시를 모두 돌려준다.

        only_latest가 False면 정정 전 보고서와 정정공시가 모두 나온다.
        고유번호 없이는 3개월까지만 조회할 수 있다(OpenDART 제한).
        """
        params = {
            "bgn_de": f"{begin:%Y%m%d}",
            "end_de": f"{end:%Y%m%d}",
            "last_reprt_at": "Y" if only_latest else "N",
            "sort": "date",
            "sort_mth": "asc",
            "page_count": "100",
        }
        if corp_code is not None:
            params["corp_code"] = corp_code
        if detail_type is not None:
            params["pblntf_detail_ty"] = detail_type

        page, total_pages = 1, 1
        while page <= total_pages:
            try:
                body = self._filings_page({**params, "page_no": str(page)}, end)
            except DartNotFoundError:
                return
            total_pages = int(body["total_page"])
            for row in body["list"]:
                yield Filing(
                    rcept_no=row["rcept_no"],
                    corp_code=row["corp_code"],
                    corp_name=row["corp_name"],
                    report_name=row["report_nm"].strip(),
                    received=row["rcept_dt"],
                    remark=row.get("rm", ""),
                    stock_code=row.get("stock_code", "").strip() or None,
                )
            page += 1

    def xbrl(self, rcept_no: str, report_code: ReportCode) -> Path:
        """재무제표 원본 압축 파일을 받아 저장된 경로를 돌려준다."""
        _check_rcept_no(rcept_no)
        path = self._cache_dir / "xbrl" / f"{rcept_no}_{report_code.value}.zip"
        self._cached_zip(
            path, "fnlttXbrl.xml", {"rcept_no": rcept_no, "reprt_code": report_code.value}
        )
        return path

    def document(self, rcept_no: str) -> Path:
        """공시 본문과 첨부 감사보고서가 든 압축 파일을 받아 저장된 경로를 돌려준다."""
        _check_rcept_no(rcept_no)
        path = self._cache_dir / "document" / f"{rcept_no}.zip"
        self._cached_zip(path, "document.xml", {"rcept_no": rcept_no})
        return path

    def correction_notice(self, rcept_no: str) -> Path:
        """공시 본문 앞쪽의 정정신고서만 받아 저장된 경로를 돌려준다.

        본문 전체는 수백 KB인데 정정신고서는 맨 앞에 있어, 다 받으면 연결을 끊는다.
        """
        _check_rcept_no(rcept_no)
        path = self._cache_dir / "notice" / f"{rcept_no}.xml"
        if not path.is_file():
            params = {"rcept_no": rcept_no}
            content = self._request("document.xml", params, _read_notice)
            self._store(path, content, "document.xml", params)
        return path

    def report_rows(
        self, endpoint: str, corp_code: str, year: int, report_code: ReportCode
    ) -> list[dict[str, str]]:
        """정기보고서 주요정보. 예: exctvSttus(임원 현황), empSttus(직원 현황)."""
        params = {
            "corp_code": corp_code,
            "bsns_year": str(year),
            "reprt_code": report_code.value,
        }
        path = (
            self._cache_dir / "report" / f"{endpoint}_{corp_code}_{year}_{report_code.value}.json"
        )
        if path.is_file():
            content = path.read_bytes()
        else:
            content = self._get(f"{endpoint}.json", params)
            self._store(path, content, f"{endpoint}.json", params)
        rows: list[dict[str, str]] = json.loads(content)["list"]
        return rows

    # ── 원본 저장 ─────────────────────────────────────────────

    def _cached_zip(self, path: Path, endpoint: str, params: Mapping[str, str]) -> bytes:
        if path.is_file():
            return path.read_bytes()
        content = self._get(endpoint, params)
        if not zipfile.is_zipfile(io.BytesIO(content)):
            raise DartError("형식", f"{endpoint} 응답이 압축 파일이 아니다")
        self._store(path, content, endpoint, params)
        return content

    def _filings_page(self, params: Mapping[str, str], end: date) -> dict:  # type: ignore[type-arg]
        # 지난 공시도 비고(정정 여부)가 바뀌므로 받은 날짜별로 저장한다.
        # 오늘이 기간에 들어 있으면 목록이 계속 늘어나므로 저장본을 쓰지 않는다.
        digest = hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()[:16]
        path = self._cache_dir / "list" / f"{self._today():%Y%m%d}" / f"{digest}.json"
        if end < self._today() and path.is_file():
            content = path.read_bytes()
        else:
            content = self._get("list.json", params)
            self._store(path, content, "list.json", params)
        body = json.loads(content)
        if not isinstance(body, dict):
            raise DartError("형식", "list.json 응답이 예상한 JSON이 아니다")
        return body

    def _store(self, path: Path, content: bytes, endpoint: str, params: Mapping[str, str]) -> None:
        _write_atomically(path, content)
        meta = {
            "endpoint": endpoint,
            "params": dict(params),
            "fetched_at": self._now().isoformat(),
            "sha256": hashlib.sha256(content).hexdigest(),
        }
        meta_path = path.with_name(path.name + ".meta.json")
        _write_atomically(meta_path, json.dumps(meta, ensure_ascii=False, indent=2).encode())

    # ── 호출 ──────────────────────────────────────────────────

    def _get(self, endpoint: str, params: Mapping[str, str]) -> bytes:
        return self._request(endpoint, params, httpx.Response.read)

    def _request(
        self,
        endpoint: str,
        params: Mapping[str, str],
        read: Callable[[httpx.Response], bytes],
    ) -> bytes:
        problem = ""
        for attempt in range(MAX_ATTEMPTS):
            if attempt:
                self._sleep(2.0**attempt)
            with self._lock:
                self._wait_for_turn()
                self._count_call()
            try:
                with self._http.stream(
                    "GET",
                    f"{BASE_URL}/{endpoint}",
                    params={"crtfc_key": self._api_key, **params},
                ) as response:
                    if response.status_code >= 500 or response.status_code == 429:
                        problem = f"HTTP {response.status_code}"
                        logger.warning("%s 호출 실패 (%s), 시도 %d", endpoint, problem, attempt + 1)
                        continue
                    if response.status_code != 200:
                        raise DartError(f"HTTP {response.status_code}", endpoint)
                    content = read(response)
            except httpx.TransportError as error:
                # 원래 예외에는 인증키가 든 요청이 붙어 있어 이름만 남긴다.
                problem = type(error).__name__
                logger.warning("%s 호출 실패 (%s), 시도 %d", endpoint, problem, attempt + 1)
                continue
            _raise_for_status(content)
            return content
        raise DartError("연결", f"{endpoint}: {MAX_ATTEMPTS}번 시도했지만 실패 ({problem})")

    def _wait_for_turn(self) -> None:
        current = self._now().timestamp()
        if self._last_call is not None:
            remaining = self._min_interval - (current - self._last_call)
            if remaining > 0:
                self._sleep(remaining)
        self._last_call = self._now().timestamp()

    def calls_today(self) -> int:
        """오늘 부른 수. 다시 시도한 것도 센다."""
        path = self._usage_path()
        return int(path.read_text()) if path.is_file() else 0

    def _count_call(self) -> None:
        used = self.calls_today()
        if used >= self._daily_limit:
            raise DartQuotaError("한도", f"오늘 {used}건을 호출해 자체 한도에 닿았다")
        _write_atomically(self._usage_path(), str(used + 1).encode())

    def _usage_path(self) -> Path:
        return self._cache_dir / "usage" / f"{self._today():%Y%m%d}.txt"

    def _today(self) -> date:
        return self._now().astimezone(KST).date()


def _check_rcept_no(rcept_no: str) -> None:
    if not re.fullmatch(r"\d{14}", rcept_no):
        raise ValueError(f"접수번호는 숫자 14자리여야 한다: {rcept_no!r}")


def _read_notice(response: httpx.Response) -> bytes:
    """압축 파일을 받는 대로 풀다가 정정신고서가 끝나면 그 앞부분만 돌려준다."""
    buffer, text, name, flags = b"", b"", "", 0
    inflater: zlib._Decompress | None = None
    for chunk in response.iter_bytes():
        buffer += chunk
        while True:
            if inflater is None:
                if not buffer.startswith(b"PK"[: len(buffer)]):
                    break  # 압축 파일이 아니면 오류 응답이다. 끝까지 받는다.
                if len(buffer) < 30:
                    break
                if not buffer.startswith(b"PK\x03\x04"):
                    raise DartNotFoundError("형식", "공시 본문에 정정신고서가 없다")
                method = int.from_bytes(buffer[8:10], "little")
                name_size, extra_size = (
                    int.from_bytes(buffer[i : i + 2], "little") for i in (26, 28)
                )
                start = 30 + name_size + extra_size
                if len(buffer) < start:
                    break
                if method != zipfile.ZIP_DEFLATED:
                    raise DartError("형식", f"모르는 압축 방식이다: {method}")
                flags = int.from_bytes(buffer[6:8], "little")
                name = buffer[30 : 30 + name_size].decode("cp437")
                buffer, inflater, text = buffer[start:], zlib.decompressobj(-zlib.MAX_WBITS), b""
            data = inflater.decompress(buffer)
            buffer = b""
            # `접수번호_00760.xml`처럼 밑줄이 붙은 파일은 첨부된 감사보고서다.
            if re.fullmatch(r"/?\d+\.xml", name):
                text += data
                if (end := text.find(b"</CORRECTION>")) >= 0:
                    return text[: end + len(b"</CORRECTION>")]
                if inflater.eof:
                    raise DartNotFoundError("형식", "공시 본문에 정정신고서가 없다")
            if not inflater.eof:
                break
            # 크기를 뒤에 적는 압축 파일은 자료 뒤에 서명과 크기 16바이트가 붙는다.
            buffer = inflater.unused_data[16 if flags & 0x08 else 0 :]
            inflater = None
    if text:
        raise DartError("형식", "정정신고서를 받다가 응답이 끊겼다")
    return buffer


def _raise_for_status(content: bytes) -> None:
    """정상 압축 파일이 아니면 JSON·XML 본문의 status를 확인한다."""
    if content.startswith(b"PK") or b"</CORRECTION>" in content:
        return
    if content.lstrip().startswith(b"{"):
        try:
            body = json.loads(content)
        except json.JSONDecodeError:
            raise DartError("형식", "JSON 응답을 읽을 수 없다") from None
        status, message = str(body.get("status", "")), str(body.get("message", ""))
    else:
        root = _parse_xml(content)
        status, message = root.findtext("status") or "", root.findtext("message") or ""
    if status == "000":
        return
    if status in {"013", "014"}:
        raise DartNotFoundError(status, message)
    if status == "020":
        raise DartQuotaError(status, message)
    raise DartError(status or "형식", message or "알 수 없는 응답")


def _parse_xml(content: bytes) -> etree._Element:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        return etree.fromstring(content, parser)
    except etree.XMLSyntaxError:
        raise DartError("형식", "XML 응답을 읽을 수 없다") from None


def _write_atomically(path: Path, content: bytes) -> None:
    """중간에 멈춰도 반쯤 쓰인 파일이 저장본으로 남지 않게 한다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        file.write(content)
    os.replace(file.name, path)
