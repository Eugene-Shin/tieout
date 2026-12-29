import threading
from collections.abc import Iterable
from datetime import date
from pathlib import Path

import pytest

from tests.xbrl_builder import write_zip
from worker.collectors.opendart import (
    DartError,
    DartNotFoundError,
    DartQuotaError,
    Filing,
    ReportCode,
)
from worker.service.filing import FetchFailed, fetch, find, open_reports

RCEPT_NO = "20260318000001"
TODAY = date(2026, 12, 29)


def listed(name: str, rcept_no: str = RCEPT_NO) -> Filing:
    return Filing(rcept_no, "00000001", "예시전자", name, rcept_no[:8], "")


class FakeDart:
    def __init__(self, folder: Path, **reports: list[Filing]) -> None:
        self.folder = folder
        self.reports = reports
        self.error: DartError | None = None
        self.available = {ReportCode.ANNUAL, ReportCode.Q3}
        self.code = "11011"
        self.name = "사업보고서"
        self.company = "예시전자"

    def filings(
        self,
        begin: date,
        end: date,
        *,
        corp_code: str | None = None,
        detail_type: str | None = None,
        only_latest: bool = False,
    ) -> Iterable[Filing]:
        if self.error:
            raise self.error
        assert (corp_code, only_latest, end <= TODAY) == ("00000001", True, True)
        return self.reports.get(detail_type or "", [])

    def document(self, rcept_no: str) -> Path:
        if self.error:
            raise self.error
        text = (
            f'<DOCUMENT><DOCUMENT-NAME ACODE="{self.code}">{self.name}</DOCUMENT-NAME>'
            f'<COMPANY-NAME AREGCIK="00000001">{self.company}</COMPANY-NAME></DOCUMENT>'
        )
        return write_zip(self.folder / "d.zip", {f"{rcept_no}.xml": text})

    def xbrl(self, rcept_no: str, report_code: ReportCode) -> Path:
        if report_code not in self.available:
            raise DartNotFoundError("014", "파일 없음")
        return self.folder / f"{report_code.name}.zip"


def test_the_latest_report_of_the_year_is_chosen(tmp_path: Path) -> None:
    dart = FakeDart(
        tmp_path,
        A001=[
            listed("[기재정정]사업보고서 (2025.12)", "20260401000009"),
            listed("사업보고서 (2025.12)", "20260318000001"),
            listed("사업보고서 (2024.12)", "20250318000001"),
        ],
    )
    assert find(dart, "00000001", 2025, "ANNUAL", TODAY).rcept_no == "20260401000009"
    with pytest.raises(FetchFailed, match="아직 제출하지"):
        find(dart, "00000001", 2026, "ANNUAL", TODAY)


def test_quarters_are_told_apart_by_the_closing_month(tmp_path: Path) -> None:
    december = FakeDart(
        tmp_path,
        A001=[listed("사업보고서 (2024.12)")],
        A003=[listed("분기보고서 (2025.09)", "2" * 14), listed("분기보고서 (2025.03)", "1" * 14)],
    )
    assert find(december, "00000001", 2025, "Q1", TODAY).rcept_no == "1" * 14
    assert find(december, "00000001", 2025, "Q3", TODAY).rcept_no == "2" * 14
    march = FakeDart(
        tmp_path,
        A001=[listed("사업보고서 (2025.03)")],
        A003=[listed("분기보고서 (2025.06)", "1" * 14), listed("분기보고서 (2025.12)", "2" * 14)],
    )
    assert find(march, "00000001", 2025, "Q3", TODAY).rcept_no == "2" * 14


def test_the_document_tells_the_company_and_the_kind_of_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TIEOUT_REPORTS", "ANNUAL,Half")
    with pytest.raises(ValueError, match="Half"):
        open_reports()
    monkeypatch.setenv("TIEOUT_REPORTS", "ANNUAL, Q1")
    dart = FakeDart(tmp_path)
    fetched = fetch(dart, RCEPT_NO)
    assert (fetched.company, fetched.title) == ("예시전자", "사업보고서")
    dart.code, dart.name = "11013", "분기보고서"
    assert fetch(dart, RCEPT_NO).xbrl.name == "Q3.zip"


def test_an_annual_report_and_its_xbrl_are_fetched_together(tmp_path: Path) -> None:
    class Together(FakeDart):
        both = threading.Barrier(2, timeout=5)

        def document(self, rcept_no: str) -> Path:
            self.both.wait()
            return super().document(rcept_no)

        def xbrl(self, rcept_no: str, report_code: ReportCode) -> Path:
            self.both.wait()
            return super().xbrl(rcept_no, report_code)

    title = "[기재정정]사업보고서 (2025.12)"
    assert fetch(Together(tmp_path), RCEPT_NO, title).xbrl.name == "ANNUAL.zip"


@pytest.mark.parametrize(
    "name", ["(주)예시전자", "예시전자(주)", "㈜예시전자", "예시전자 주식회사"]
)
def test_the_legal_form_is_left_out_of_the_company_name(tmp_path: Path, name: str) -> None:
    dart = FakeDart(tmp_path)
    dart.company = name
    assert fetch(dart, RCEPT_NO).company == "예시전자"


def test_a_report_not_yet_opened_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dart = FakeDart(tmp_path)
    dart.code, dart.name = "11012", "반기보고서"
    dart.available = {ReportCode.HALF}
    assert fetch(dart, RCEPT_NO).title == "반기보고서"
    monkeypatch.setenv("TIEOUT_REPORTS", "ANNUAL")
    with pytest.raises(FetchFailed, match="지금은 사업보고서만"):
        fetch(dart, RCEPT_NO)


def test_failures_are_explained_in_plain_words(tmp_path: Path) -> None:
    dart = FakeDart(tmp_path)
    dart.available = set()
    with pytest.raises(FetchFailed, match="XBRL"):
        fetch(dart, RCEPT_NO)
    dart.code = "10001"
    with pytest.raises(FetchFailed, match="만 검증"):
        fetch(dart, RCEPT_NO)
    for error, message, again in (
        (DartNotFoundError("014", "비밀"), "접수번호를 확인", False),
        (DartQuotaError("020", "비밀"), "내일 다시", False),
        (DartError("연결", "비밀"), "잠시 뒤", True),
    ):
        dart.error = error
        with pytest.raises(FetchFailed, match=message) as raised:
            fetch(dart, RCEPT_NO)
        assert raised.value.again is again
        assert "비밀" not in str(raised.value)
