from training.datasets.earlier import choose
from worker.collectors.opendart import Filing


def filing(rcept: str, name: str, corp: str = "00000001") -> Filing:
    return Filing(rcept, corp, "회사", name, rcept[:8], "")


def test_one_annual_report_per_receipt_year() -> None:
    filings = [
        filing("20240320000001", "사업보고서 (2023.12)"),
        filing("20240515000002", "분기보고서 (2024.03)"),
        filing("20250318000003", "사업보고서 (2024.12)"),
    ]
    assert choose(filings, (2025, 2024)) == [
        {"corp": "00000001", "rcept": "20250318000003", "year": 2025},
        {"corp": "00000001", "rcept": "20240320000001", "year": 2024},
    ]


def test_a_year_with_a_correction_is_skipped() -> None:
    # 정정 전후 공시는 평가 자료라 학습에 쓰지 않는다.
    filings = [
        filing("20250318000003", "사업보고서 (2024.12)"),
        filing("20250601000004", "[기재정정]사업보고서 (2024.12)"),
        filing("20240320000001", "사업보고서 (2023.12)"),
    ]
    assert [row["year"] for row in choose(filings, (2025, 2024))] == [2024]


def test_two_annual_reports_in_one_year_are_skipped() -> None:
    # 결산월을 바꾼 해처럼 어느 쪽이 그 해 보고서인지 모호하면 쓰지 않는다.
    filings = [
        filing("20250318000003", "사업보고서 (2024.12)"),
        filing("20250901000005", "사업보고서 (2025.06)"),
    ]
    assert choose(filings, (2025,)) == []
