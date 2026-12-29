"""요청한 공시를 찾아 OpenDART에서 받는다."""

import os
import re
from collections.abc import Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Protocol

from worker.collectors.opendart import (
    DartError,
    DartNotFoundError,
    DartQuotaError,
    Filing,
    ReportCode,
)
from worker.parsing.document import DocumentFormatError, read_document

_DETAIL = {"ANNUAL": "A001", "HALF": "A002", "Q1": "A003", "Q3": "A003"}
_TITLES = {
    "ANNUAL": "사업보고서",
    "HALF": "반기보고서",
    "Q1": "1분기보고서",
    "Q3": "3분기보고서",
}
# 본문에 적힌 보고서 종류. 1분기와 3분기는 같은 번호를 쓰는 공시가 있어 둘 다 받아 본다.
_CODES = {
    "11011": (ReportCode.ANNUAL,),
    "11012": (ReportCode.HALF,),
    "11013": (ReportCode.Q1, ReportCode.Q3),
    "11014": (ReportCode.Q3, ReportCode.Q1),
}
_TITLE_PERIOD = re.compile(r"\((\d{4})\.(\d{2})\)")
_DOCUMENT_NAME = re.compile(r'<DOCUMENT-NAME ACODE="(\d+)"[^>]*>([^<]*)')
_COMPANY_NAME = re.compile(r"<COMPANY-NAME[^>]*>([^<]*)")
_LEGAL_FORM = re.compile(r"\(주\)|㈜|주식회사")


def open_reports() -> list[str]:
    """지금 받는 보고서. 적지 않으면 모두 받는다. API 서버의 설정과 같아야 한다."""
    listed = os.environ.get("TIEOUT_REPORTS") or ",".join(_TITLES)
    names = [name.strip() for name in listed.split(",")]
    if unknown := [name for name in names if name not in _TITLES]:
        raise ValueError(f"TIEOUT_REPORTS에 모르는 보고서가 있다: {', '.join(unknown)}")
    return names


def not_open() -> str:
    return f"지금은 {', '.join(_TITLES[name] for name in open_reports())}만 검증할 수 있습니다."


class FetchFailed(Exception):
    """공시를 받지 못했다. 메시지는 화면에 그대로 보여 준다."""

    def __init__(self, message: str, *, again: bool = False) -> None:
        super().__init__(message)
        # 잠시 뒤 다시 하면 될 수 있는지.
        self.again = again


class Dart(Protocol):
    def filings(
        self,
        begin: date,
        end: date,
        *,
        corp_code: str | None = None,
        detail_type: str | None = None,
        only_latest: bool = False,
    ) -> Iterable[Filing]: ...

    def document(self, rcept_no: str) -> Path: ...

    def xbrl(self, rcept_no: str, report_code: ReportCode) -> Path: ...


@dataclass(frozen=True, slots=True)
class Fetched:
    rcept_no: str
    company: str
    title: str
    xbrl: Path
    body: Path


def find(dart: Dart, corp_code: str, year: int, report: str, today: date) -> Filing:
    """그 해에 끝난 기간의 보고서 가운데 가장 늦게 낸 것. 정정했으면 정정한 공시다."""
    begin, end = date(year, 1, 1), min(date(year + 1, 12, 31), today)

    def listed(detail: str) -> dict[tuple[int, int], Filing]:
        rows = dart.filings(begin, end, corp_code=corp_code, detail_type=detail, only_latest=True)
        periods = (
            (_period(row.report_name), row) for row in sorted(rows, key=lambda r: r.rcept_no)
        )
        return {period: row for period, row in periods if period}

    try:
        found = listed(_DETAIL[report])
        closing = 12
        if report in ("Q1", "Q3"):
            # 분기보고서 이름에는 몇 분기인지 없고 끝난 달만 있다. 결산월로 가린다.
            annual = listed(_DETAIL["ANNUAL"])
            closing = next((month for _, month in annual), closing)
    except DartError as error:
        raise _failed(error, "공시를 찾을 수 없습니다.") from None
    for (ended, month), filing in found.items():
        quarter = {3: "Q1", 9: "Q3"}.get((month - closing) % 12)
        if ended == year and (report not in ("Q1", "Q3") or quarter == report):
            return filing
    raise FetchFailed("그 사업연도의 보고서를 찾을 수 없습니다. 아직 제출하지 않았을 수 있습니다.")


def fetch(dart: Dart, rcept_no: str, title: str | None = None) -> Fetched:
    """OpenDART가 연결마다 느리게 보내, 이름으로 사업보고서인 줄 알면 본문과 XBRL을 함께 받는다."""
    with ThreadPoolExecutor(1) as pool:
        is_annual = title is not None and "사업보고서" in title
        early = pool.submit(dart.xbrl, rcept_no, ReportCode.ANNUAL) if is_annual else None
        return _fetch(dart, rcept_no, title, early)


def _fetch(dart: Dart, rcept_no: str, title: str | None, early: Future[Path] | None) -> Fetched:
    try:
        body = dart.document(rcept_no)
    except DartError as error:
        raise _failed(error, "공시를 찾을 수 없습니다. 접수번호를 확인해 주세요.") from None
    try:
        _, text = read_document(body)
    except DocumentFormatError:
        raise FetchFailed("공시 원문을 읽지 못했습니다.") from None
    document, company = _DOCUMENT_NAME.search(text), _COMPANY_NAME.search(text)
    codes = _CODES.get(document[1]) if document else None
    if document is None or codes is None or codes[0].name not in open_reports():
        raise FetchFailed(not_open())
    missing = "재무제표 원본(XBRL)이 없는 공시입니다."
    for code in codes:
        try:
            if early and code is ReportCode.ANNUAL:
                xbrl = early.result()
            else:
                xbrl = dart.xbrl(rcept_no, code)
        except DartNotFoundError:
            continue
        except DartError as error:
            raise _failed(error, missing) from None
        name = _LEGAL_FORM.sub("", company[1]).strip() if company else ""
        return Fetched(rcept_no, name or "-", title or document[2].strip(), xbrl, body)
    raise FetchFailed(missing)


def _period(report_name: str) -> tuple[int, int] | None:
    match = _TITLE_PERIOD.search(report_name)
    return (int(match[1]), int(match[2])) if match else None


def _failed(error: DartError, not_found: str) -> FetchFailed:
    if isinstance(error, DartNotFoundError):
        return FetchFailed(not_found)
    if isinstance(error, DartQuotaError):
        return FetchFailed(
            "오늘 전자공시에서 받을 수 있는 양을 모두 썼습니다. 내일 다시 이용해 주세요."
        )
    return FetchFailed("전자공시 서버가 응답하지 않습니다. 잠시 뒤 다시 시도해 주세요.", again=True)
