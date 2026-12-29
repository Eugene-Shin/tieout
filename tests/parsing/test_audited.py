from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path

import pytest

from tests.body_builder import RCEPT_NO, document
from tests.notes_builder import paragraph, table, unit
from tests.statements_builder import audited, build_filing
from tests.xbrl_builder import write_zip
from worker.parsing.audited import AuditedRow, load_audited
from worker.parsing.body import Statement
from worker.parsing.model import Scope

POSITION = (Statement.FINANCIAL_POSITION, Scope.SEPARATE)


def _rows(tmp_path: Path, *blocks: str) -> tuple[AuditedRow, ...]:
    return load_audited(build_filing(tmp_path / "f.zip", separate=blocks)).rows[POSITION]


def _amounts(rows: Sequence[AuditedRow]) -> list[tuple[str, list[Decimal | None]]]:
    return [(row.label, [cell.value if cell else None for cell in row.cells]) for row in rows]


def test_reads_the_attached_statement_but_not_the_notes(tmp_path: Path) -> None:
    block = audited("재 무 상 태 표", ("자 산", "", "", ""), ("I. 유동자산", "4,5", "1,000", "900"))
    path = build_filing(tmp_path / "f.zip", separate=[block], consolidated=[block])
    found = load_audited(path)
    assert set(found.rows) == {POSITION, (Statement.FINANCIAL_POSITION, Scope.CONSOLIDATED)}
    assert found.files[Scope.SEPARATE] == f"{RCEPT_NO}_00760.xml"
    assert _amounts(found.rows[POSITION]) == [("I. 유동자산", [Decimal(1000), Decimal(900)])]


def test_amount_may_sit_in_either_of_the_two_columns_of_a_year(tmp_path: Path) -> None:
    """세부 금액은 왼쪽 칸, 합계는 오른쪽 칸에 적는 표."""
    grid = table(
        [("과 목", "주석", ('COLSPAN="2"', "제 25(당) 기말"), ('COLSPAN="2"', "제 24(전) 기말"))],
        ("유동자산", "", "", "1,000", "", "900"),
        ("현금", "3", "400", "", "300", ""),
        ("재고", "3", "400", "500", "300", ""),
    )
    assert _amounts(_rows(tmp_path, unit(caption="재무상태표"), grid)) == [
        ("유동자산", [Decimal(1000), Decimal(900)]),
        ("현금", [Decimal(400), Decimal(300)]),
        ("재고", [None, Decimal(300)]),
    ]


@pytest.mark.parametrize(
    ("text", "value"),
    [("(-)1,234", -1234), ("628원", 628), ("( 1,234 )", -1234), ("1,2345", None)],
)
def test_ways_of_writing_an_amount(tmp_path: Path, text: str, value: int | None) -> None:
    rows = _rows(tmp_path, audited("재무상태표", ("자본조정", "", text, "1,000")))
    assert _amounts(rows) == [("자본조정", [value, Decimal(1000)])]


def test_dash_beside_an_amount_and_merged_headings(tmp_path: Path) -> None:
    grid = table(
        [("과 목", ('COLSPAN="2"', "제 25(당) 기말"), ('COLSPAN="2"', "제 24(전) 기말"))],
        (('COLSPAN="5"', "자산"),),
        ("유동자산", "-", "1,000", "-", "-"),
    )
    rows = _rows(tmp_path, unit(caption="재무상태표"), grid)
    assert _amounts(rows) == [("유동자산", [Decimal(1000), Decimal(0)])]


@pytest.mark.parametrize(
    "header",
    [
        ("과목", "당기말", "전기말"),
        ("과목", "제 25(당) 기 기말", "제 24(전) 기 기말"),
        ("과목", "제 25 기 (당) 기말", "제 24 기 (전) 기말"),
        ("과목", "제 25 기말", "제 24 기말"),
    ],
)
def test_year_names(tmp_path: Path, header: Sequence[str]) -> None:
    rows = _rows(tmp_path, audited("재무상태표", ("자산", "1,000", "900"), header=header))
    assert _amounts(rows) == [("자산", [Decimal(1000), Decimal(900)])]


def test_opening_and_unaudited_columns(tmp_path: Path) -> None:
    header = ("과목", "제25(당)기말", "제24(전)기말(감사받지 아니한 재무제표)", "제24(전)기초")
    rows = _rows(tmp_path, audited("재무상태표", ("자산", "1,000", "900", "800"), header=header))
    assert _amounts(rows) == [("자산", [Decimal(1000), None])]
    assert rows[0].cells[1] is None


def test_title_in_a_paragraph_and_a_separate_unit(tmp_path: Path) -> None:
    blocks = [
        paragraph("포 괄 손 익 계 산 서"),
        paragraph("제 25(당) 기 2025년 1월 1일부터 2025년 12월 31일까지"),
        unit("천원"),
        table([("과목", "제25(당)기", "제24(전)기")], ("매출액", "1,000", "900")),
    ]
    found = load_audited(build_filing(tmp_path / "f.zip", separate=blocks))
    (row,) = found.rows[Statement.PROFIT_OR_LOSS, Scope.SEPARATE]
    assert row.cells[0] is not None
    assert (row.cells[0].value, row.precision.digits) == (Decimal(1_000_000), -3)


@pytest.mark.parametrize(
    ("label", "digits"),
    [
        ("지배주주당기순이익", -3),
        ("비지배주주당기총포괄이익(손실)", -3),
        ("지배기업소유주당기순이익(손실)", -3),
        ("기본주당기순이익(손실)", 0),
        ("지배기업주주당기순이익", -3),
        ("우선주주당기순이익", 0),
        ("종류주주당기순이익", 0),
        ("지배주주주당기순이익", 0),
        ("지배기업소유주주당기순이익", 0),
        ("지배주주당기주당이익", 0),
        ("1.기본주당이익 (단위:원)", 0),
    ],
)
def test_only_per_share_rows_are_in_won(tmp_path: Path, label: str, digits: int) -> None:
    """`지배주주 당기순이익`을 붙여 쓰면 `주당`이 들어 있지만 표의 단위를 따른다."""
    block = audited("손익계산서", (label, "", "1,000", "900"), unit_name="천원")
    found = load_audited(build_filing(tmp_path / "f.zip", separate=[block]))
    (row,) = found.rows[Statement.PROFIT_OR_LOSS, Scope.SEPARATE]
    assert row.precision.digits == digits
    assert _amounts([row]) == [(label, [Decimal(amount).scaleb(-digits) for amount in (1000, 900)])]


def test_split_income_statement_is_read_in_order(tmp_path: Path) -> None:
    path = build_filing(
        tmp_path / "f.zip",
        separate=[
            audited("손익계산서", ("매출액", "", "1,000", "900")),
            audited("포괄손익계산서", ("당기순이익", "", "1,100", "990")),
        ],
    )
    rows = load_audited(path).rows[Statement.PROFIT_OR_LOSS, Scope.SEPARATE]
    assert [row.label for row in rows] == ["매출액", "당기순이익"]


@pytest.mark.parametrize(
    ("block", "reason"),
    [
        (audited("재무상태표", ("자산", "", "1,000", "900"), unit_name="USD"), "USD"),
        (
            audited("재무상태표", ("자산", "1,000", "900"), header=("과목", "금액", "비고")),
            "당기와 전기 열을 알 수 없음",
        ),
        (
            audited("재무상태표", ("자산", "", "1,000", "900")).replace("</TR>", "", 2),
            "형식이 깨져 있음",
        ),
    ],
)
def test_unreadable_statement_is_reported(tmp_path: Path, block: str, reason: str) -> None:
    found = load_audited(build_filing(tmp_path / "f.zip", separate=[block]))
    assert found.rows == {}
    assert any(reason in problem for problem in found.problems[Scope.SEPARATE])


def test_filing_without_an_audit_report(tmp_path: Path) -> None:
    found = load_audited(build_filing(tmp_path / "f.zip"))
    assert (found.rows, found.files) == ({}, {})


def test_report_without_attached_statements(tmp_path: Path) -> None:
    path = write_zip(tmp_path / "f.zip", {f"{RCEPT_NO}_00760.xml": document()})
    assert load_audited(path).problems == {Scope.SEPARATE: ("첨부된 재무제표를 찾지 못함",)}
