"""종전 기준과 새 기준의 차이를 적은 조정표가 맞게 더해지는지 본다."""

import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tests.notes_builder import build_notes, paragraph, table, unit
from tests.xbrl_builder import ROOT, SEPARATE, FactSpec, NoteTableSpec, ReportSpec, build
from worker.parsing.model import Period, Scope, XbrlReport
from worker.parsing.notes import FilingNotes, load_notes
from worker.parsing.xbrl import load_report
from worker.verifier.finding import Cause, Finding, Verdict
from worker.verifier.reconciliation import (
    verify_line_items,
    verify_profit_reconciliations,
    verify_profit_statements,
)
from worker.verifier.reconciliation_table import (
    COMPONENTS_AXIS,
    NEW_MEMBER,
    OLD_MEMBER,
    is_reconciliation,
)
from worker.verifier.rule import load_rules
from worker.verifier.standard import OPERATING_PROFIT

RULES = {rule.id: rule for rule in load_rules(ROOT)}
PROFIT = RULES["operating-profit-reconciliation"]
STATEMENT = RULES["operating-profit-statement"]
LINES = RULES["line-item-reconciliation"]
OK, POSSIBLE, UNKNOWN = Verdict.CONSISTENT, Verdict.POSSIBLE, Verdict.NOT_VERIFIABLE

THIS, LAST = "2027-01-01~2027-12-31", "2026-01-01~2026-12-31"
YEAR = Period(date(2027, 12, 31), date(2027, 1, 1))
HALF = Period(date(2027, 6, 30), date(2027, 1, 1))
NEW, OLD = "제1118호에 따른 영업이익", "제1001호에 따른 영업이익"
GAIN, RENT = "entity00000001_GainMember", "entity00000001_RentMember"
type Row = Sequence[str | tuple[str, str]]


def _case(path: str) -> dict[str, Any]:
    found: dict[str, Any] = json.loads((ROOT / path).read_text(encoding="utf-8"))
    return found


def _report(
    tmp_path: Path,
    *facts: FactSpec,
    period: Period | None = YEAR,
    tables: Sequence[NoteTableSpec] = (),
) -> XbrlReport:
    spec = ReportSpec(
        facts or [FactSpec("ifrs-full_Assets", "1", member=SEPARATE, period="2027-12-31")],
        [],
        note_tables=tables,
        labels={GAIN: "처분이익", RENT: "임대수익"},
    )
    report = load_report(build(tmp_path / "r.zip", spec))
    return replace(report, metadata=replace(report.metadata, period=period))


def _notes(tmp_path: Path, *blocks: str, unit_name: str = "백만원") -> FilingNotes:
    return load_notes(
        build_notes(tmp_path / "b.zip", paragraph("1. 영업손익"), unit(unit_name), *blocks)
    )


def _profit(
    tmp_path: Path,
    *rows: Row,
    header: Sequence[Row] = (("세부 항목", "당기"),),
    period: Period | None = YEAR,
) -> tuple[Finding, ...]:
    notes = _notes(tmp_path, table(header, *rows))
    return verify_profit_reconciliations(_report(tmp_path, period=period), PROFIT, notes)


def _tagged(member: str, value: str | None, decimals: str | None = "0") -> FactSpec:
    dimension = (
        f'<xbrldi:explicitMember dimension="{COMPONENTS_AXIS.replace("_", ":", 1)}">'
        f"{member.replace('_', ':', 1)}</xbrldi:explicitMember>"
    )
    fact = FactSpec(
        OPERATING_PROFIT, value or "", decimals, SEPARATE, THIS, extra_dimension=dimension
    )
    return replace(fact, nil=value is None)


# ── 규칙 사례 ─────────────────────────────────────────────


@pytest.mark.parametrize("case", ["valid", "violation"])
def test_profit_rule_cases(tmp_path: Path, case: str) -> None:
    found = _case(getattr(PROFIT.tests, case))
    findings = _profit(tmp_path, *found["rows"], header=[found["header"]])
    assert {str(f.period): f.verdict.value for f in findings} == found["expected"]


@pytest.mark.parametrize("case", ["valid", "violation"])
def test_statement_rule_cases(tmp_path: Path, case: str) -> None:
    found = _case(getattr(STATEMENT.tests, case))
    facts = [
        FactSpec(OPERATING_PROFIT, value, "-6", SEPARATE, period)
        for period, value in found["statement"].items()
    ]
    notes = _notes(tmp_path, table([found["header"]], *found["rows"]))
    findings = verify_profit_statements(_report(tmp_path, *facts), STATEMENT, notes)
    assert {str(f.period): f.verdict.value for f in findings} == found["expected"]


@pytest.mark.parametrize("case", ["valid", "violation"])
def test_line_rule_cases(tmp_path: Path, case: str) -> None:
    found = _case(getattr(LINES.tests, case))
    notes = _notes(tmp_path, table(found["header"], *found["rows"]))
    findings = verify_line_items(_report(tmp_path), LINES, notes)
    assert {f.total_label: f.verdict.value for f in findings} == found["expected"]


# ── 조정표의 합계 ─────────────────────────────────────────


def test_a_mismatch_carries_everything_needed_to_recheck(tmp_path: Path) -> None:
    (finding,) = _profit(tmp_path, (NEW, "1,000"), ("처분이익", "(120)"), (OLD, "970"))
    assert (finding.verdict, finding.cause) == (POSSIBLE, Cause.AMOUNT)
    assert (finding.scope, finding.period) == (Scope.SEPARATE, YEAR)
    result = finding.recalculation
    assert result is not None
    assert (result.reported, result.computed) == (Decimal(970_000_000), Decimal(880_000_000))
    assert (result.difference, result.tolerance) == (Decimal(90_000_000), Decimal(1_500_000))
    assert result.expression == "1,000,000,000 + (-120,000,000) = 880,000,000"
    assert [e.label for e in finding.evidence] == [OLD, NEW, "처분이익"]
    assert all(e.location.line and e.location.file for e in finding.evidence)


def test_the_example_with_merged_cells_is_read(tmp_path: Path) -> None:
    """금융감독원과 회계기준원 모범사례의 표 모양."""
    wide = 'COLSPAN="4"'
    grid = table(
        [("범주구분", "손익계산서 표시 항목", "세부 항목", "주석", "당기", "전기", "참조")],
        ((wide, NEW), "1,000", "2,000", ""),
        (('COLSPAN="7"', "①영업 범주 항목 중 제1001호 영업이익에서 제외하는 항목"),),
        (
            ('ROWSPAN="2"', "영업 범주"),
            ('ROWSPAN="2"', "기타영업수익"),
            "유형자산처분이익",
            "8",
            "(120)",
            "(200)",
            "a",
        ),
        ("외환차이", "8", "30", "-", "b"),
        (('COLSPAN="7"', "② 투자·재무 범주 항목 중 제1001호 영업이익에 반영하는 항목"),),
        ("투자 범주", "임대수익", "임대수익", "9", "50", "1,000", "c"),
        ((wide, "제1001호 문단 한138.2에 따라 산정된 영업이익"), "960", "2,800", ""),
    )
    findings = verify_profit_reconciliations(_report(tmp_path), PROFIT, _notes(tmp_path, grid))
    assert [(str(f.period), f.verdict) for f in findings] == [(THIS, OK), (LAST, OK)]


@pytest.mark.parametrize(
    "rows",
    [
        # 종전 영업이익에서 시작하는 표.
        [(OLD, "960"), ("처분이익", "40"), (NEW, "1,000")],
        # 새 영업이익에만 있어 빼는 금액을 양수로 적은 표.
        [(NEW, "1,000"), ("처분이익", "40"), (OLD, "960")],
        [("영업이익", "1,000"), ("처분이익", "(40)"), ("종전 기준 영업손익", "960")],
        [("Ⅰ. 영업이익(손실)", "(1,000)"), ("처분이익", "(40)"), (OLD, "(1,040)")],
        [(NEW, "1,000"), (OLD, "1,000")],
        # 중간 합계는 다시 더하지 않는다.
        [(NEW, "1,000"), ("이익", "(40)"), ("손실", "10"), ("조정 합계", "(30)"), (OLD, "970")],
        # 합계 한 줄만 적은 표.
        [(NEW, "1,000"), ("조정 합계", "(30)"), (OLD, "970")],
        [(NEW, "1,000"), ("처분이익", "(40)"), ("설명", ""), (OLD, "960"), ("영업이익률", "5,000")],
    ],
)
def test_ways_of_writing_the_same_table(tmp_path: Path, rows: list[Row]) -> None:
    (finding,) = _profit(tmp_path, *rows)
    assert finding.verdict is OK


@pytest.mark.parametrize(
    ("rows", "reason"),
    [
        (
            [(NEW, "1,000"), ("처분이익", "xx"), (OLD, "960")],
            "금액을 읽을 수 없는 줄이 있음: 처분이익",
        ),
        (
            [(NEW, "1,000"), ("처분이익", "(40)"), (OLD, "")],
            "두 영업손익 가운데 하나를 읽을 수 없음",
        ),
        ([(NEW, "1,000"), (OLD, "960")], "두 영업손익은 다른데 조정 항목을 찾지 못함"),
        (
            [(NEW, "1,000"), ("이익", "(40)"), ("소계", "(50)"), (OLD, "970")],
            "중간 합계로 보이는 줄이 있어 더할 줄을 확실히 정할 수 없음",
        ),
        (
            [(NEW, "1,000"), (NEW, "1,000"), ("이익", "(40)"), (OLD, "970")],
            "두 영업손익의 줄이 둘 이상이라 어느 것인지 정할 수 없음",
        ),
    ],
)
def test_what_cannot_be_read_is_not_judged(tmp_path: Path, rows: list[Row], reason: str) -> None:
    (finding,) = _profit(tmp_path, *rows)
    assert (finding.verdict, finding.reason) == (UNKNOWN, reason)


def test_a_single_reversed_sign_is_named(tmp_path: Path) -> None:
    rows = [(NEW, "1,000"), ("이익", "40"), ("없음", "0"), ("임대", "100"), (OLD, "1,060")]
    (finding,) = _profit(tmp_path, *rows)
    assert (finding.verdict, finding.cause) == (POSSIBLE, Cause.AMOUNT)
    assert "'이익'의 부호를 반대로 하면 맞음" in finding.reason


def test_details_and_their_subtotal_are_never_added_together(tmp_path: Path) -> None:
    # 조정을 두 번 더하면 틀린 표가 맞아 보인다.
    rows = [(NEW, "1,000"), ("이익", "(30)"), ("손실", "(10)"), ("조정 합계", "(40)"), (OLD, "920")]
    (finding,) = _profit(tmp_path, *rows)
    assert finding.verdict is POSSIBLE
    result = finding.recalculation
    assert result is not None
    assert result.computed == Decimal(960_000_000)


@pytest.mark.parametrize(
    "name", ["조정 합계액", "조정 총액", "합계(①+②)", "조정 합계(주1)", "차이"]
)
def test_a_total_row_under_any_name_is_not_added_again(tmp_path: Path, name: str) -> None:
    rows = [(NEW, "1,000"), ("이익", "(40)"), ("손실", "10"), (name, "(30)"), (OLD, "970")]
    (finding,) = _profit(tmp_path, *rows)
    assert finding.verdict in (OK, UNKNOWN)
    assert (finding.verdict is UNKNOWN) == (name == "차이")


def test_a_table_with_only_a_total(tmp_path: Path) -> None:
    (finding,) = _profit(tmp_path, (NEW, "1,000"), ("조정액", "(30)"), (OLD, "960"))
    assert finding.verdict is POSSIBLE


def test_without_a_table_the_rule_says_so(tmp_path: Path) -> None:
    (finding,) = _profit(tmp_path, ("재고", "1,000"))
    assert (finding.verdict, finding.scope) == (UNKNOWN, Scope.SEPARATE)
    assert finding.reason == "종전 기준 영업손익과의 조정표를 찾지 못함"
    (finding,) = verify_profit_reconciliations(_report(tmp_path), PROFIT, None)
    assert finding.reason == "종전 기준 영업손익과의 조정표를 찾지 못함"


def test_a_body_without_xbrl_is_checked_for_the_scopes_it_prints(tmp_path: Path) -> None:
    empty = replace(_report(tmp_path), facts=())
    notes = _notes(tmp_path, table([("구분", "당기")], ("재고", "1,000")))
    (finding,) = verify_profit_reconciliations(empty, PROFIT, notes)
    assert (finding.verdict, finding.scope) == (UNKNOWN, Scope.SEPARATE)


def test_nothing_to_look_at_is_recorded_once(tmp_path: Path) -> None:
    empty = replace(_report(tmp_path), facts=())
    (finding,) = verify_profit_reconciliations(empty, PROFIT, None)
    assert (finding.verdict, finding.scope) == (UNKNOWN, None)


# ── 기간 ──────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("columns", "period", "expected"),
    [
        (
            ("당분기", "전분기"),
            Period(date(2027, 3, 31), date(2027, 1, 1)),
            ["2027-01-01~2027-03-31", "2026-01-01~2026-03-31"],
        ),
        (("당반기 3개월", "당반기 누적"), HALF, ["2027-04-01~2027-06-30", "2027-01-01~2027-06-30"]),
        (
            ("당반기(누적)", "전반기(누적)"),
            HALF,
            ["2027-01-01~2027-06-30", "2026-01-01~2026-06-30"],
        ),
        # 3개월인지 누적인지 적지 않았으면 알 수 없다.
        (("당반기", "전반기"), HALF, ["None", "None"]),
        (("당기", "금액"), YEAR, [THIS, "None"]),
        (("당기초", "당기"), YEAR, ["None", THIS]),
        (("당기 3개월", "전기"), YEAR, ["None", LAST]),
        (("당기", "전기"), None, ["None", "None"]),
        (
            ("당기", "전기"),
            Period(date(2028, 2, 29), date(2027, 3, 1)),
            ["2027-03-01~2028-02-29", "2026-03-01~2027-02-28"],
        ),
        (
            ("당기", "전기"),
            Period(date(2029, 2, 28), date(2028, 3, 1)),
            ["2028-03-01~2029-02-28", "2027-03-01~2028-02-29"],
        ),
    ],
)
def test_the_period_of_each_column(
    tmp_path: Path, columns: tuple[str, str], period: Period | None, expected: list[str]
) -> None:
    rows = [(NEW, "1,000", "2,000"), ("이익", "(40)", "-"), (OLD, "960", "2,000")]
    found = _profit(tmp_path, *rows, header=[("구분", *columns)], period=period)
    assert [str(f.period) for f in found] == expected
    # 기간을 몰라도 한 열 안의 합계는 확인할 수 있다.
    assert [f.verdict for f in found] == [OK, OK]


def test_the_caption_gives_the_period_when_the_header_does_not(tmp_path: Path) -> None:
    grid = table([("구분", "금액")], (NEW, "1,000"), ("이익", "(40)"), (OLD, "960"))
    notes = _notes(tmp_path, paragraph("(전기)"), unit("백만원"), grid)
    (finding,) = verify_profit_reconciliations(_report(tmp_path), PROFIT, notes)
    assert str(finding.period) == LAST


# ── XBRL ──────────────────────────────────────────────────


def _verify_tagged(
    tmp_path: Path, *facts: FactSpec, tables: Sequence[NoteTableSpec] = ()
) -> tuple[Finding, ...]:
    report = _report(tmp_path, *facts, tables=tables)
    return verify_profit_reconciliations(report, PROFIT, None)


@pytest.mark.parametrize(
    ("old", "verdict", "cause"),
    [("930", OK, None), ("940", POSSIBLE, Cause.AMOUNT), ("1170", POSSIBLE, Cause.SIGN)],
)
def test_tagged_tables_are_added_by_member(
    tmp_path: Path, old: str, verdict: Verdict, cause: Cause | None
) -> None:
    facts = (
        _tagged(NEW_MEMBER, "1000"),
        _tagged(GAIN, "-120"),
        _tagged(RENT, "50"),
        _tagged(OLD_MEMBER, old),
    )
    (finding,) = _verify_tagged(tmp_path, *facts)
    assert (finding.verdict, finding.cause, str(finding.period)) == (verdict, cause, THIS)
    assert [e.label for e in finding.evidence][2:] == ["처분이익", "임대수익"]


def test_tagged_tables_come_before_the_printed_ones(tmp_path: Path) -> None:
    facts = (_tagged(NEW_MEMBER, "1000"), _tagged(OLD_MEMBER, "1000"))
    notes = _notes(tmp_path, table([("구분", "당기")], (NEW, "1,000"), (OLD, "2,000")))
    (finding,) = verify_profit_reconciliations(_report(tmp_path, *facts), PROFIT, notes)
    assert finding.verdict is OK


def test_parents_in_the_declared_hierarchy_are_not_added_again(tmp_path: Path) -> None:
    parent = "entity00000001_AllMember"
    facts = (
        _tagged(NEW_MEMBER, "1000"),
        _tagged(parent, "-70"),
        _tagged(GAIN, "-120"),
        _tagged(RENT, "50"),
        _tagged(OLD_MEMBER, "930"),
    )
    members = {"dart_OperatingProfitReconciliationComponentsDomain": [parent], parent: [GAIN, RENT]}
    tables = [NoteTableSpec({OPERATING_PROFIT: []}, {COMPONENTS_AXIS: members})]
    (finding,) = _verify_tagged(tmp_path, *facts, tables=tables)
    assert finding.verdict is OK
    assert len(finding.evidence) == 4


def test_a_level_without_an_amount_does_not_hide_the_parent(tmp_path: Path) -> None:
    parent, middle = "entity00000001_AllMember", "entity00000001_MiddleMember"
    facts = (
        _tagged(NEW_MEMBER, "1000"),
        _tagged(parent, "-70"),
        _tagged(GAIN, "-120"),
        _tagged(RENT, "50"),
        _tagged(OLD_MEMBER, "930"),
    )
    # 잘못 만든 공시의 계층은 돌고 돌 수 있다.
    members = {"dart_Domain": [parent], parent: [middle], middle: [GAIN, RENT, middle]}
    tables = [NoteTableSpec({OPERATING_PROFIT: []}, {COMPONENTS_AXIS: members})]
    (finding,) = _verify_tagged(tmp_path, *facts, tables=tables)
    assert finding.verdict is OK


@pytest.mark.parametrize(
    ("facts", "reason"),
    [
        (
            [_tagged(NEW_MEMBER, "1000"), _tagged(GAIN, "5")],
            "조정표에 두 영업손익이 함께 있지 않음",
        ),
        (
            [_tagged(NEW_MEMBER, "1000"), _tagged(OLD_MEMBER, None)],
            "조정표에 두 영업손익이 함께 있지 않음",
        ),
        (
            [_tagged(NEW_MEMBER, "1000"), _tagged(OLD_MEMBER, "9", decimals=None)],
            f"{OPERATING_PROFIT}: 정밀도(decimals)가 없어 허용 오차를 정할 수 없음",
        ),
        # 조정 항목을 다른 항목 이름으로 적으면 무엇을 더할지 알 수 없다.
        (
            [
                _tagged(NEW_MEMBER, "1000"),
                _tagged(GAIN, "5"),
                replace(_tagged(RENT, "50"), concept="entity00000001_Rent"),
                _tagged(OLD_MEMBER, "1055"),
            ],
            "조정표의 금액이 여러 항목에 나뉘어 있어 더할 금액을 정할 수 없음",
        ),
    ],
)
def test_an_unexpected_tagging_is_not_judged(
    tmp_path: Path, facts: list[FactSpec], reason: str
) -> None:
    findings = _verify_tagged(tmp_path, *facts)
    assert [(f.verdict, f.reason) for f in findings] == [(UNKNOWN, reason)]


# ── 조정표와 손익계산서 ───────────────────────────────────


def _compare(tmp_path: Path, value: str | None, header: str = "당기") -> Finding:
    facts = [FactSpec(OPERATING_PROFIT, value, "0", SEPARATE, THIS)] if value else []
    notes = _notes(
        tmp_path, table([("구분", header)], (NEW, "1,000"), ("이익", "(40)"), (OLD, "960"))
    )
    (finding,) = verify_profit_statements(_report(tmp_path, *facts), STATEMENT, notes)
    return finding


def test_the_statement_amount_is_shown_beside_the_table(tmp_path: Path) -> None:
    finding = _compare(tmp_path, "1100000000")
    assert (finding.verdict, finding.cause) == (POSSIBLE, Cause.AMOUNT)
    result = finding.recalculation
    assert result is not None
    assert (result.reported, result.computed) == (Decimal(1_100_000_000), Decimal(1_000_000_000))
    assert [e.value for e in finding.evidence] == [1_100_000_000, 1_000_000_000]


def test_a_sign_only_difference_is_a_tagging_problem(tmp_path: Path) -> None:
    finding = _compare(tmp_path, "-1000000000")
    assert (finding.verdict, finding.cause) == (POSSIBLE, Cause.SIGN)


@pytest.mark.parametrize(
    ("value", "header", "reason"),
    [
        (None, "당기", "손익계산서에 제1118호의 영업손익이 없음"),
        ("1000000000", "금액", "조정표가 어느 기간의 것인지 알 수 없음"),
    ],
)
def test_statement_comparison_needs_both_amounts(
    tmp_path: Path, value: str | None, header: str, reason: str
) -> None:
    finding = _compare(tmp_path, value, header)
    assert (finding.verdict, finding.reason) == (UNKNOWN, reason)


def test_an_unusable_statement_amount_is_reported(tmp_path: Path) -> None:
    facts = [FactSpec(OPERATING_PROFIT, v, "0", SEPARATE, THIS) for v in ("1", "5")]
    notes = _notes(tmp_path, table([("구분", "당기")], (NEW, "1,000"), (OLD, "1,000")))
    (finding,) = verify_profit_statements(_report(tmp_path, *facts), STATEMENT, notes)
    assert (finding.verdict, "서로 다른 값" in finding.reason) == (UNKNOWN, True)


def test_a_table_that_cannot_be_read_is_not_compared(tmp_path: Path) -> None:
    notes = _notes(tmp_path, table([("구분", "당기")], (NEW, "1,000"), (OLD, "")))
    (finding,) = verify_profit_statements(_report(tmp_path), STATEMENT, notes)
    assert finding.reason == "두 영업손익 가운데 하나를 읽을 수 없음"


# ── 항목별 조정표 ─────────────────────────────────────────

LINE_HEADER = ("표시항목", "제1001호 금액", "차이 조정", "제1118호 금액")


def _lines(tmp_path: Path, *rows: Row, header: Row = LINE_HEADER) -> tuple[Finding, ...]:
    notes = _notes(tmp_path, table([header], *rows))
    return verify_line_items(_report(tmp_path), LINES, notes)


def test_a_line_mismatch_carries_everything_needed_to_recheck(tmp_path: Path) -> None:
    (finding,) = _lines(tmp_path, ("매출액", "5,000", "(200)", "4,700"))
    assert (finding.verdict, finding.cause) == (POSSIBLE, Cause.AMOUNT)
    result = finding.recalculation
    assert result is not None
    assert (result.reported, result.computed) == (Decimal(4_700_000_000), Decimal(4_800_000_000))
    assert result.expression == "5,000,000,000 + (-200,000,000) = 4,800,000,000"
    assert [e.value for e in finding.evidence] == [4_700_000_000, 5_000_000_000, -200_000_000]


def test_each_amount_of_a_line_is_named_after_its_column(tmp_path: Path) -> None:
    (finding,) = _lines(tmp_path, ("매출액", "5,000", "(200)", "4,700"))
    assert finding.total_label == "매출액"
    assert [e.label for e in finding.evidence] == [
        "매출액 (제1118호 금액)",
        "매출액 (제1001호 금액)",
        "매출액 (차이 조정)",
    ]


@pytest.mark.parametrize(
    "header",
    [
        [("구분", "조정 전(제1001호)", "조정", "조정 후(제1118호)")],
        [
            ("구분", *("제1118호 도입에 따른 조정내역",) * 3),
            ("구분", "제1001호 금액", "조정", "제1118호 금액"),
        ],
        [("구분", "제1001호", "차이", "제1118호"), ("구분", "금액", "금액", "금액")],
    ],
)
def test_usual_headers_are_understood(tmp_path: Path, header: Sequence[Row]) -> None:
    notes = _notes(tmp_path, table(header, ("매출액", "5,000", "(200)", "4,900")))
    (finding,) = verify_line_items(_report(tmp_path), LINES, notes)
    assert finding.verdict is POSSIBLE


def test_expenses_written_as_positive_amounts(tmp_path: Path) -> None:
    # 비용이 줄어 이익이 는 만큼을 조정에 양수로 적는 표가 있을 수 있다.
    (finding,) = _lines(tmp_path, ("매출원가", "3,000", "200", "2,800"))
    assert finding.verdict is OK
    result = finding.recalculation
    assert result is not None
    assert (result.computed, result.difference) == (Decimal(2_800_000_000), Decimal(0))
    assert [e.weight for e in finding.evidence] == [1, 1, -1]


def test_columns_repeated_for_two_periods(tmp_path: Path) -> None:
    header = ("표시항목", *("종전 금액", "재분류 조정", "기타 조정", "제1118호 금액") * 2)
    row = ("매출액", "5,000", "(200)", "100", "4,900", "9,000", "-", "", "8,000")
    assert [f.verdict for f in _lines(tmp_path, row, header=header)] == [OK, POSSIBLE]


def test_an_adjustment_of_the_prior_year_is_not_an_amount_before_it(tmp_path: Path) -> None:
    header = ("표시항목", "제1001호 전기말", "조정 전기말", "제1118호 전기말")
    (finding,) = _lines(tmp_path, ("매출액", "5,000", "(200)", "4,800"), header=header)
    assert finding.verdict is OK


def test_columns_that_start_from_the_new_amount(tmp_path: Path) -> None:
    header = ("표시항목", "제1118호 금액", "조정", "종전 금액")
    rows = [("매출액", "4,800", "200", "5,000"), ("매출원가", "3,000", "200", "9,000")]
    found = _lines(tmp_path, *rows, header=header)
    assert [f.verdict for f in found] == [OK, POSSIBLE]
    assert [e.value for e in found[1].evidence] == [3_000_000_000, 9_000_000_000, 200_000_000]


def test_rows_without_amounts_are_left_out(tmp_path: Path) -> None:
    rows = [("비용", "", "", ""), ("기타", "-", "-", "-"), ("매출액", "5,000", "(200)", "4,800")]
    assert [f.total_label for f in _lines(tmp_path, *rows)] == ["매출액"]


def test_the_period_comes_from_the_caption(tmp_path: Path) -> None:
    grid = table([LINE_HEADER], ("매출액", "5,000", "(200)", "4,800"))
    notes = _notes(tmp_path, paragraph("(전기)"), unit("백만원"), grid)
    (finding,) = verify_line_items(_report(tmp_path), LINES, notes)
    assert str(finding.period) == LAST


@pytest.mark.parametrize(
    ("header", "row", "reason"),
    [
        (
            ("표시항목", "제1001호 금액", "제1118호 금액", "차이 조정"),
            ("매출액", "5,000", "4,800", "(200)"),
            "종전 금액, 조정, 새 금액의 열을 차례대로 찾지 못함",
        ),
        (
            ("표시항목", "제1001호 금액", "차이 조정", "제1118호 금액", "비율"),
            ("매출액", "5,000", "(200)", "4,800", "1,000"),
            "종전 금액, 조정, 새 금액의 열을 차례대로 찾지 못함",
        ),
        (
            LINE_HEADER,
            ("매출액", "5,000", ('COLSPAN="2"', "4,800")),
            "금액을 읽을 수 없는 칸이 있음",
        ),
    ],
)
def test_lines_that_cannot_be_read(tmp_path: Path, header: Row, row: Row, reason: str) -> None:
    assert [(f.verdict, f.reason) for f in _lines(tmp_path, row, header=header)] == [
        (UNKNOWN, reason)
    ]


def test_without_a_line_table_the_rule_says_so(tmp_path: Path) -> None:
    (finding,) = _lines(
        tmp_path, ("매출액", "5,000", "1,000", "1,000"), header=("가", "나", "다", "라")
    )
    assert finding.reason == "손익계산서 항목별 조정표를 찾지 못함"


# ── 다른 규칙과의 구분 ────────────────────────────────────


def test_only_reconciliation_tables_are_recognised(tmp_path: Path) -> None:
    notes = _notes(
        tmp_path,
        table([("구분", "당기")], (NEW, "1,000"), (OLD, "1,000")),
        table([LINE_HEADER], ("매출액", "5,000", "(200)", "4,800")),
        table([("구분", "당기")], ("영업이익", "1,000"), ("법인세", "1,000")),
        table([("구분", "변경 전", "조정", "변경 후")], ("매출액", "5,000", "(200)", "4,800")),
        # 회계정책을 바꾸어 다시 작성한 표는 제1118호의 표가 아니다.
        table([("구분", "조정 전", "조정", "조정 후")], ("매출액", "5,000", "(200)", "4,800")),
    )
    assert [is_reconciliation(found) for found in notes.tables] == [True, True, False, False, False]


# ── 연결과 별도, 통화 ─────────────────────────────────────


def test_the_scope_is_part_of_the_name(tmp_path: Path) -> None:
    # 결과 화면은 이 이름으로 같은 줄을 모은다. 연결과 별도가 섞이면 안 된다.
    notes = _notes(tmp_path, table([("구분", "당기")], (NEW, "1,000"), (OLD, "1,000")))
    report = _report(tmp_path, FactSpec(OPERATING_PROFIT, "1000000000", "0", SEPARATE, THIS))
    for verify, rule in (
        (verify_profit_reconciliations, PROFIT),
        (verify_profit_statements, STATEMENT),
        (verify_line_items, LINES),
    ):
        (finding,) = verify(report, rule, notes)
        assert finding.statement.endswith(" - 별도")


def test_a_filing_in_another_currency(tmp_path: Path) -> None:
    facts = [
        FactSpec(OPERATING_PROFIT, "1000", "0", SEPARATE, THIS),
        _tagged(NEW_MEMBER, "1000"),
        _tagged(OLD_MEMBER, "1000"),
    ]
    report = _report(tmp_path, *facts)
    report = replace(report, facts=tuple(replace(fact, unit="USD") for fact in report.facts))
    (finding,) = verify_profit_statements(report, STATEMENT, None)
    assert finding.verdict is OK
