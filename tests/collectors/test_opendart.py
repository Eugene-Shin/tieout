import io
import json
import logging
import zipfile
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from worker.collectors.opendart import (
    DartError,
    DartNotFoundError,
    DartQuotaError,
    Filing,
    OpenDartClient,
    ReportCode,
)

KEY = "k" * 40
RCEPT_NO = "20260310002820"
CORP_XML = """<result>
<list><corp_code>00126380</corp_code><corp_name>삼성전자</corp_name>
<stock_code>005930</stock_code><modify_date>20260101</modify_date></list>
<list><corp_code>00000002</corp_code><corp_name>비상장</corp_name>
<stock_code> </stock_code><modify_date>20260101</modify_date></list></result>"""

type Handler = Callable[[httpx.Request], httpx.Response]


class Clock:
    """실제로 기다리지 않고 시간만 흐르게 한다."""

    def __init__(self) -> None:
        self.current = datetime(2026, 12, 28, 14, 30, tzinfo=UTC)
        self.slept: list[float] = []

    def now(self) -> datetime:
        return self.current

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.current += timedelta(seconds=seconds)


class Server:
    def __init__(self, *responses: httpx.Response | Exception) -> None:
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def _client(
    tmp_path: Path, server: Handler, clock: Clock, daily_limit: int = 100
) -> OpenDartClient:
    return OpenDartClient(
        KEY,
        tmp_path,
        http=httpx.Client(transport=httpx.MockTransport(server)),
        daily_limit=daily_limit,
        sleep=clock.sleep,
        now=clock.now,
    )


def _zip(name: str = "a.xbrl", content: str = "<x/>") -> httpx.Response:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(name, content)
    return httpx.Response(200, content=buffer.getvalue())


def _status(code: str) -> httpx.Response:
    text = f"<result><status>{code}</status><message>안내</message></result>"
    return httpx.Response(200, content=text.encode())


def _page(number: int, total: int) -> httpx.Response:
    row = {
        "corp_code": "00126380",
        "corp_name": "삼성전자",
        "report_nm": "[기재정정]사업보고서 (2025.12)" if number == 2 else "사업보고서 (2025.12)",
        "rcept_no": f"2026031000282{number}",
        "rcept_dt": "20260310",
        "rm": "연",
    }
    return httpx.Response(200, json={"status": "000", "total_page": total, "list": [row]})


def test_xbrl_is_downloaded_once_and_recorded(tmp_path: Path) -> None:
    server = Server(_zip())
    client = _client(tmp_path, server, Clock())
    path = client.xbrl(RCEPT_NO, ReportCode.ANNUAL)
    assert client.xbrl(RCEPT_NO, ReportCode.ANNUAL) == path
    assert len(server.requests) == 1
    assert zipfile.is_zipfile(path)
    assert dict(server.requests[0].url.params) == {
        "crtfc_key": KEY,
        "rcept_no": RCEPT_NO,
        "reprt_code": "11011",
    }
    meta = path.with_name(path.name + ".meta.json").read_text()
    assert KEY not in meta
    assert json.loads(meta)["params"]["rcept_no"] == RCEPT_NO


def test_document_is_downloaded_once(tmp_path: Path) -> None:
    server = Server(_zip(f"{RCEPT_NO}.xml"))
    client = _client(tmp_path, server, Clock())
    path = client.document(RCEPT_NO)
    assert client.document(RCEPT_NO) == path
    assert path == tmp_path / "document" / f"{RCEPT_NO}.zip"
    (request,) = server.requests
    assert request.url.path == "/api/document.xml"
    assert dict(request.url.params) == {"crtfc_key": KEY, "rcept_no": RCEPT_NO}


@pytest.mark.parametrize(
    ("code", "error"),
    [
        ("013", DartNotFoundError),
        ("014", DartNotFoundError),
        ("020", DartQuotaError),
        ("010", DartError),
    ],
)
def test_error_body_instead_of_zip(tmp_path: Path, code: str, error: type[DartError]) -> None:
    server = Server(_status(code))
    with pytest.raises(error, match=code):
        _client(tmp_path, server, Clock()).xbrl(RCEPT_NO, ReportCode.ANNUAL)
    assert len(server.requests) == 1
    assert not list(tmp_path.glob("xbrl/*"))


def test_retries_temporary_failures_with_growing_waits(tmp_path: Path) -> None:
    clock = Clock()
    server = Server(httpx.Response(503), httpx.ConnectTimeout("느림"), _zip())
    _client(tmp_path, server, clock).xbrl(RCEPT_NO, ReportCode.ANNUAL)
    assert clock.slept == [2.0, 4.0]


def test_key_never_reaches_errors_or_logs(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    server = Server(*[httpx.ConnectError(f"주소 {KEY}") for _ in range(4)])
    with pytest.raises(DartError) as caught:
        _client(tmp_path, server, Clock()).xbrl(RCEPT_NO, ReportCode.ANNUAL)
    assert KEY not in str(caught.value)
    assert KEY not in caplog.text
    assert caught.value.__context__ is None


def test_calls_are_spaced(tmp_path: Path) -> None:
    clock = Clock()
    client = _client(tmp_path, Server(_zip(), _zip()), clock)
    client.xbrl(RCEPT_NO, ReportCode.ANNUAL)
    client.xbrl(RCEPT_NO, ReportCode.HALF)
    assert clock.slept == [pytest.approx(0.2)]


def test_daily_limit_is_shared_between_runs_and_resets_in_kst(tmp_path: Path) -> None:
    clock = Clock()  # 한국 시각 23:30
    server = Server(_zip(), _zip())
    _client(tmp_path, server, clock, daily_limit=1).xbrl(RCEPT_NO, ReportCode.ANNUAL)
    second = _client(tmp_path, server, clock, daily_limit=1)
    with pytest.raises(DartQuotaError):
        second.xbrl(RCEPT_NO, ReportCode.HALF)
    clock.sleep(3600)
    second.xbrl(RCEPT_NO, ReportCode.HALF)


def test_filings_follow_pages_and_flag_corrections(tmp_path: Path) -> None:
    server = Server(_page(1, 2), _page(2, 2))
    client = _client(tmp_path, server, Clock())

    def collect() -> list[Filing]:
        return list(client.filings(date(2026, 3, 1), date(2026, 3, 31), corp_code="00126380"))

    assert [filing.is_correction for filing in collect()] == [False, True]
    collect()
    assert len(server.requests) == 2
    assert server.requests[1].url.params["page_no"] == "2"


def test_todays_filings_are_not_served_from_cache(tmp_path: Path) -> None:
    server = Server(_page(1, 1), _page(1, 1))
    client = _client(tmp_path, server, Clock())
    for _ in range(2):
        list(client.filings(date(2026, 12, 1), date(2026, 12, 28)))
    assert len(server.requests) == 2


def test_no_filings_is_an_empty_result(tmp_path: Path) -> None:
    server = Server(httpx.Response(200, json={"status": "013", "message": "없음"}))
    assert not list(_client(tmp_path, server, Clock()).filings(date(2026, 3, 1), date(2026, 3, 2)))


def test_corp_codes(tmp_path: Path) -> None:
    server = Server(_zip("CORPCODE.xml", CORP_XML))
    samsung, private = _client(tmp_path, server, Clock()).corp_codes()
    assert (samsung.corp_code, samsung.stock_code) == ("00126380", "005930")
    assert private.stock_code is None


def test_rejects_malformed_arguments(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="40자리"):
        OpenDartClient("짧음", tmp_path)
    with pytest.raises(ValueError, match="14자리"):
        _client(tmp_path, Server(), Clock()).xbrl("../../etc", ReportCode.ANNUAL)


def test_report_rows_are_downloaded_once(tmp_path: Path) -> None:
    rows = [{"fo_bbm": "본사", "sm": "971"}]
    server = Server(httpx.Response(200, json={"status": "000", "list": rows}))
    client = _client(tmp_path, server, Clock())
    for _ in range(2):
        assert client.report_rows("empSttus", "00298270", 2025, ReportCode.ANNUAL) == rows
    assert len(server.requests) == 1
    assert server.requests[0].url.path.endswith("/empSttus.json")
    assert server.requests[0].url.params["bsns_year"] == "2025"


NOTICE = "<DOCUMENT><CORRECTION>" + "정정 " * 3000 + "</CORRECTION>"


def _document_zip(*names: str, notice: str = NOTICE) -> httpx.Response:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in names:
            attached = "_" in name
            archive.writestr(name, "감사보고서" * 500 if attached else notice + "본문" * 9000)
    content = buffer.getvalue()
    chunks = [content[i : i + 37] for i in range(0, len(content), 37)]
    return httpx.Response(200, content=iter(chunks))


@pytest.mark.parametrize(
    "names",
    [
        (f"{RCEPT_NO}.xml",),
        (f"/{RCEPT_NO}.xml",),
        (f"{RCEPT_NO}_00760.xml", f"{RCEPT_NO}.xml"),
    ],
)
def test_correction_notice_stops_after_the_notice(tmp_path: Path, names: tuple[str, ...]) -> None:
    server = Server(_document_zip(*names))
    client = _client(tmp_path, server, Clock())
    path = client.correction_notice(RCEPT_NO)
    assert path.read_text(encoding="utf-8") == NOTICE
    assert client.correction_notice(RCEPT_NO) == path
    assert len(server.requests) == 1


@pytest.mark.parametrize(
    "response",
    [
        _document_zip(f"{RCEPT_NO}.xml", notice="<DOCUMENT>"),
        _document_zip(f"{RCEPT_NO}_00760.xml"),
        _status("014"),
    ],
)
def test_correction_notice_missing(tmp_path: Path, response: httpx.Response) -> None:
    with pytest.raises(DartNotFoundError):
        _client(tmp_path, Server(response), Clock()).correction_notice(RCEPT_NO)
