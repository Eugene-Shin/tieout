from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from tests.body_builder import RCEPT_NO
from tests.statements_builder import DURATION, INSTANT, Tagged, build_filing, tagged
from worker.parsing.body import Statement
from worker.parsing.model import Period, Scope
from worker.parsing.statements import load_statements

ASSETS = Tagged("자산총계", "ifrs-full_Assets", ("1,000", "900"), ("CFY", "PFY"))
POSITION = (Statement.FINANCIAL_POSITION, Scope.SEPARATE)


def test_cells_carry_the_tag_and_the_period(tmp_path: Path) -> None:
    found = load_statements(build_filing(tmp_path / "f.zip", tagged("BS_S", ASSETS)))
    (row,) = found.rows[POSITION]
    assert (found.file, row.label, row.concept) == (
        f"{RCEPT_NO}.xml",
        "자산총계",
        "ifrs-full_Assets",
    )
    current, prior = row.cells
    assert (current.value, current.context_id, current.years_ago) == (Decimal(1000), "CFY", 0)
    assert (prior.value, prior.context_id, prior.years_ago) == (Decimal(900), "PFY", 1)
    assert current.period == Period(date(2025, 12, 31))


def test_income_statement_columns_are_durations(tmp_path: Path) -> None:
    revenue = Tagged("매출액", "ifrs-full_Revenue", ("10", "9"))
    found = load_statements(
        build_filing(tmp_path / "f.zip", tagged("IS_C1", revenue, terms=DURATION))
    )
    (row,) = found.rows[Statement.PROFIT_OR_LOSS, Scope.CONSOLIDATED]
    assert row.cells[1].period == Period(date(2024, 12, 31), date(2024, 1, 1))
    assert row.cells[1].context_id == ""


def test_income_statement_split_in_two_tables_is_read_in_order(tmp_path: Path) -> None:
    profit = Tagged("당기순이익", "ifrs-full_ProfitLoss", ("10", "9"))
    total = Tagged("총포괄이익", "ifrs-full_ComprehensiveIncome", ("12", "8"))
    path = build_filing(
        tmp_path / "f.zip",
        tagged("IS_S", profit, terms=DURATION),
        tagged("CIS_S", total, terms=DURATION),
    )
    rows = load_statements(path).rows[Statement.PROFIT_OR_LOSS, Scope.SEPARATE]
    assert [row.label for row in rows] == ["당기순이익", "총포괄이익"]


def test_negated_cells_are_marked(tmp_path: Path) -> None:
    row = Tagged("유형자산의 취득", "ifrs-full_Purchase", ("(500)", "-"), negated=True)
    found = load_statements(build_filing(tmp_path / "f.zip", tagged("CF_S", row, terms=DURATION)))
    (read,) = found.rows[Statement.CASH_FLOWS, Scope.SEPARATE]
    assert (read.cells[0].value, read.cells[0].negated) == (Decimal(-500), True)


def test_per_share_amounts_keep_their_own_unit(tmp_path: Path) -> None:
    per_share = Tagged("기본주당이익 (단위 : 원)", "ifrs-full_BasicEarnings", ("120", "90"))
    revenue = Tagged("매출액", "ifrs-full_Revenue", ("10", "9"))
    group = tagged("IS_S", revenue, per_share, terms=DURATION, unit_name="천원")
    rows = load_statements(build_filing(tmp_path / "f.zip", group)).rows
    first, second = rows[Statement.PROFIT_OR_LOSS, Scope.SEPARATE]
    assert (first.cells[0].value, first.cells[0].precision.digits) == (Decimal(10000), -3)
    assert (second.cells[0].value, second.cells[0].precision.digits) == (Decimal(120), 0)


def test_equity_cells_use_only_the_context(tmp_path: Path) -> None:
    closing = Tagged("2025.12.31 (기말자본)", "dart_Equity", ("100", "700"), ("A", "B"))
    group = tagged("EF_S", closing, terms=DURATION, columns=("자본금", "이익잉여금"))
    rows = load_statements(build_filing(tmp_path / "f.zip", group)).rows
    (row,) = rows[Statement.CHANGES_IN_EQUITY, Scope.SEPARATE]
    assert [(c.column, c.context_id, c.period) for c in row.cells] == [
        ("자본금", "A", None),
        ("이익잉여금", "B", None),
    ]


def test_rows_without_tags_and_blank_cells(tmp_path: Path) -> None:
    group = tagged("BS_S", Tagged("유동자산", "ifrs-full_CurrentAssets", ("", "5"))).replace(
        "<TBODY>\n<TR>", "<TBODY>\n<TR><TE>자산</TE><TE></TE><TE></TE></TR><TR>", 1
    )
    (row,) = load_statements(build_filing(tmp_path / "f.zip", group)).rows[POSITION]
    assert [cell.value for cell in row.cells] == [None, Decimal(5)]
    assert not row.cells[0].text


def test_rows_with_amounts_are_read_without_tags(tmp_path: Path) -> None:
    group = tagged("BS_S", Tagged("자산", "", ("", "")), Tagged("자산총계", "", ("1,000", "")))
    (row,) = load_statements(build_filing(tmp_path / "f.zip", group)).rows[POSITION]
    assert (row.label, row.concept) == ("자산총계", "")
    assert [cell.value for cell in row.cells] == [Decimal(1000), None]


@pytest.mark.parametrize(
    ("group", "reason"),
    [
        (tagged("BS_S", ASSETS, unit_name="USD"), "금액 단위를 알 수 없음: USD"),
        (tagged("BS_S", ASSETS, terms=INSTANT[:1]), "열의 기간을 알 수 없음: 제 24 기"),
        (tagged("BS_S", ASSETS).replace("</TR>", "", 1), "표의 XML 형식이 깨져 있음"),
        (tagged("BS_S", Tagged("자산", "a", ("1",))), "'자산' 행의 칸 수가 머리글과 다름"),
        (tagged("BS_S", ASSETS).replace("THEAD", "TBODY"), "머리글이 있는 표가 0개임"),
    ],
)
def test_unreadable_statement_is_reported(tmp_path: Path, group: str, reason: str) -> None:
    found = load_statements(build_filing(tmp_path / "f.zip", group))
    assert found.rows == {}
    assert found.problems == {POSITION: reason}


def test_unmarked_tables_are_consolidated_next_to_separate_ones(tmp_path: Path) -> None:
    # 2022 사업연도까지의 이름. 손익계산서 두 표는 `IS2`, `IS3`으로 적었다.
    profit = Tagged("당기순이익", "", ("10", "9"))
    total = Tagged("총포괄이익", "", ("12", "8"))
    path = build_filing(
        tmp_path / "f.zip",
        tagged("IS2", profit, terms=DURATION),
        tagged("IS3", total, terms=DURATION),
        tagged("BS_S", ASSETS),
    )
    found = load_statements(path)
    rows = found.rows[Statement.PROFIT_OR_LOSS, Scope.CONSOLIDATED]
    assert [row.label for row in rows] == ["당기순이익", "총포괄이익"]
    assert found.problems == {}


def test_unmarked_table_is_not_guessed(tmp_path: Path) -> None:
    found = load_statements(build_filing(tmp_path / "f.zip", tagged("BS", ASSETS)))
    assert found.rows == {}
    assert found.problems == dict.fromkeys(
        [(Statement.FINANCIAL_POSITION, scope) for scope in Scope],
        "표에 연결·별도 표시가 없음",
    )
