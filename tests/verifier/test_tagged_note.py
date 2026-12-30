"""상세 태깅된 주석의 세부 금액을 더해 본문 금액과 비교한다."""

from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path

import pytest

from tests.xbrl_builder import (
    ROOT,
    SEPARATE,
    FactSpec,
    NoteTableSpec,
    RelationSpec,
    ReportSpec,
    build,
)
from worker.normalize.schema import normalize
from worker.normalize.taxonomy import load_taxonomies
from worker.parsing.xbrl import load_report
from worker.verifier.calculation import SCOPE_AXIS
from worker.verifier.finding import Cause, Finding, Verdict
from worker.verifier.note_amount import DISCONTINUED
from worker.verifier.reconciliation_table import COMPONENTS_AXIS
from worker.verifier.rule import Rule, load_rules
from worker.verifier.tagged_note import REPORTED_AMOUNT, verify_tagged_notes

PPE, INCOME = "ifrs-full_PropertyPlantAndEquipment", "ifrs-full_FinanceIncome"
INTEREST, DIVIDEND = "ifrs-full_InterestIncome", "ifrs-full_DividendIncome"
CLASSES, AMOUNTS = "ifrs-full_ClassesOfPpeAxis", "ifrs-full_CarryingAmountAxis"
LAND, BUILDINGS, TOOLS = "ifrs-full_LandMember", "ifrs-full_BuildingsMember", "dart_ToolsMember"
GROSS, DEPRECIATION = "ifrs-full_GrossMember", "ifrs-full_DepreciationMember"
NOW, BEFORE, EARLIER = "2025-12-31", "2024-12-31", "2023-12-31"
YEAR, LAST_YEAR = "2025-01-01~2025-12-31", "2024-01-01~2024-12-31"
ROLE = "http://example.com/role/D210005"
BY_CLASS = {CLASSES: {"ifrs-full_PpeMember": [LAND, BUILDINGS, TOOLS]}}
BY_AMOUNT = {AMOUNTS: {"ifrs-full_CarryingAmountMember": [GROSS, DEPRECIATION, REPORTED_AMOUNT]}}
BY_SCOPE = {SCOPE_AXIS: {"ifrs-full_ConsolidatedMember": ["ifrs-full_SeparateMember"]}}
CLASS_TABLE = NoteTableSpec({PPE: []}, BY_CLASS)
AMOUNT_TABLE = NoteTableSpec({PPE: []}, BY_AMOUNT, "http://example.com/D822105b", "[D822105b] 장부")
LINE_TABLE = NoteTableSpec({INCOME: [INTEREST, DIVIDEND]}, name="[D834335a] 금융수익 | Finance")


@pytest.fixture
def rule() -> Rule:
    (found,) = [r for r in load_rules(ROOT) if r.id == "note-amount"]
    return found


def _fact(
    concept: str, value: int, period: str, member: str = "", axis: str = CLASSES, d: str = "0"
) -> FactSpec:
    extra = (
        f'<xbrldi:explicitMember dimension="{axis.replace("_", ":", 1)}">'
        f"{member.replace('_', ':', 1)}</xbrldi:explicitMember>"
        if member
        else ""
    )
    return FactSpec(concept, str(value), d, SEPARATE, period, extra_dimension=extra)


def _split(
    period: str, total: int, parts: Mapping[str, int], axis: str = CLASSES
) -> list[FactSpec]:
    return [_fact(PPE, total, period), *(_fact(PPE, v, period, m, axis) for m, v in parts.items())]


def _verify(
    tmp_path: Path,
    rule: Rule,
    facts: Sequence[FactSpec],
    *tables: NoteTableSpec,
    statement: Sequence[str] = (PPE, INCOME, DISCONTINUED),
) -> list[Finding]:
    spec = ReportSpec(
        facts,
        [RelationSpec("ifrs-full_Total", dict.fromkeys(statement, "1"), ROLE)],
        roles={ROLE: "[D210005] 재무상태표 - 별도 | Statement"},
        labels={PPE: "유형자산", LAND: "토지 [구성요소]", BUILDINGS: "건물", INTEREST: "이자수익"},
        note_tables=tables,
    )
    report = normalize(load_report(build(tmp_path / "r.zip", spec)), load_taxonomies(ROOT)).report
    return list(verify_tagged_notes(report, rule))


def _verdicts(findings: Sequence[Finding]) -> dict[str, Verdict]:
    assert len({str(f.period) for f in findings}) == len(findings)
    return {str(f.period): f.verdict for f in findings}


GOOD = _split(BEFORE, 700, {LAND: 300, BUILDINGS: 400})


def test_details_that_add_up_to_the_statement_are_consistent(tmp_path: Path, rule: Rule) -> None:
    facts = [*_split(NOW, 900, {LAND: 300, BUILDINGS: 600}), *GOOD]
    found = _verify(tmp_path, rule, facts, CLASS_TABLE)
    assert _verdicts(found) == {NOW: Verdict.CONSISTENT, BEFORE: Verdict.CONSISTENT}


def test_mismatch_carries_everything_needed_to_recheck(tmp_path: Path, rule: Rule) -> None:
    facts = [*_split(NOW, 900, {LAND: 300, BUILDINGS: 650}), *GOOD]
    found = _verify(tmp_path, rule, facts, CLASS_TABLE)
    assert _verdicts(found) == {NOW: Verdict.POSSIBLE, BEFORE: Verdict.CONSISTENT}
    (finding,) = [f for f in found if f.cause]
    assert finding.cause is Cause.AMOUNT
    result = finding.recalculation
    assert result is not None
    assert [result.reported, result.computed, result.difference] == [900, 950, -50]
    assert result.expression == "주석 [D822105a] 유형자산의 공시: 토지 300 + 건물 650 = 950"
    assert [e.value for e in finding.evidence] == [900, 300, 650]
    assert all(e.location.line for e in finding.evidence)


def test_line_items_below_the_total_are_added(tmp_path: Path, rule: Rule) -> None:
    facts = [
        *(_fact(c, v, YEAR) for c, v in ((INCOME, 100), (INTEREST, 60), (DIVIDEND, 59))),
        *(_fact(c, v, LAST_YEAR) for c, v in ((INCOME, 80), (INTEREST, 50), (DIVIDEND, 30))),
    ]
    found = _verify(tmp_path, rule, facts, LINE_TABLE)
    assert _verdicts(found) == {YEAR: Verdict.POSSIBLE, LAST_YEAR: Verdict.CONSISTENT}


def test_subtotal_without_an_amount_is_replaced_by_its_details(tmp_path: Path, rule: Rule) -> None:
    nested = NoteTableSpec(
        {PPE: []}, {CLASSES: {"ifrs-full_PpeMember": [LAND, TOOLS], LAND: [BUILDINGS]}}
    )
    facts = _split(NOW, 900, {BUILDINGS: 300, TOOLS: 600})
    assert _verdicts(_verify(tmp_path, rule, facts, nested)) == {NOW: Verdict.CONSISTENT}


def test_circular_hierarchy_ends(tmp_path: Path, rule: Rule) -> None:
    circular = NoteTableSpec({PPE: []}, {CLASSES: {"ifrs-full_PpeMember": [LAND], LAND: [LAND]}})
    (found,) = _verify(tmp_path, rule, [_fact(PPE, 1, NOW)], circular)
    assert found.verdict is Verdict.NOT_VERIFIABLE


def test_table_that_never_adds_up_is_not_compared(tmp_path: Path, rule: Rule) -> None:
    """두 해 모두 다르면 담은 범위가 다른 표인지 오류인지 알 수 없다."""
    facts = [*_split(NOW, 900, {LAND: 1, BUILDINGS: 2}), *_split(BEFORE, 700, {LAND: 1})]
    (finding,) = _verify(tmp_path, rule, facts, CLASS_TABLE)
    assert finding.verdict is Verdict.NOT_VERIFIABLE
    assert "더해서 본문 금액이 되는" in finding.reason


def test_one_matching_detail_does_not_link_a_table(tmp_path: Path, rule: Rule) -> None:
    """한 해에 전부가 한 종류였을 뿐, 그 종류가 항목 전체를 뜻하지는 않는다."""
    facts = [*_split(NOW, 900, {LAND: 500}), *_split(BEFORE, 700, {LAND: 700})]
    (finding,) = _verify(tmp_path, rule, facts, CLASS_TABLE)
    assert finding.verdict is Verdict.NOT_VERIFIABLE


def test_missing_detail_is_not_verifiable(tmp_path: Path, rule: Rule) -> None:
    facts = [*_split(NOW, 900, {LAND: 300}), *GOOD]
    found = _verify(tmp_path, rule, facts, CLASS_TABLE)
    assert _verdicts(found) == {NOW: Verdict.NOT_VERIFIABLE, BEFORE: Verdict.CONSISTENT}
    assert found[0].missing == ("건물",)


def test_zero_only_details_and_older_periods_are_ignored(tmp_path: Path, rule: Rule) -> None:
    facts = [
        *_split(NOW, 900, {LAND: 0, BUILDINGS: 0}),
        *GOOD,
        *_split(EARLIER, 500, {LAND: 1, BUILDINGS: 2}),
    ]
    assert _verdicts(_verify(tmp_path, rule, facts, CLASS_TABLE)) == {BEFORE: Verdict.CONSISTENT}


def test_truncated_amounts_are_within_one_unit_per_line(tmp_path: Path, rule: Rule) -> None:
    def parts(period: str, total: int, *values: int) -> list[FactSpec]:
        details = zip((LAND, BUILDINGS), values, strict=True)
        return [
            _fact(PPE, total, period),
            *(_fact(PPE, v, period, m, d="-3") for m, v in details),
        ]

    facts = [*parts(NOW, 901_998, 300_000, 600_000), *parts(BEFORE, 706_999, 300_000, 400_000)]
    found = _verify(tmp_path, rule, [*facts], CLASS_TABLE)
    assert _verdicts(found) == {NOW: Verdict.CONSISTENT, BEFORE: Verdict.POSSIBLE}


def test_flipped_sign_is_an_input_problem(tmp_path: Path, rule: Rule) -> None:
    facts = [
        *_split(NOW, 700, {GROSS: 900, DEPRECIATION: 200}, AMOUNTS),
        *_split(BEFORE, 600, {GROSS: 900, DEPRECIATION: -300}, AMOUNTS),
    ]
    found = _verify(tmp_path, rule, facts, AMOUNT_TABLE)
    assert _verdicts(found) == {NOW: Verdict.POSSIBLE, BEFORE: Verdict.CONSISTENT}
    assert found[0].cause is Cause.SIGN


def test_repeated_statement_amount_is_compared_on_its_own(tmp_path: Path, rule: Rule) -> None:
    """`공시금액`은 본문 금액을 주석에 다시 적는 구성요소다. 다른 구성요소와 더하지 않는다."""
    facts = [
        *_split(NOW, 700, {GROSS: 5, REPORTED_AMOUNT: 710}, AMOUNTS),
        *_split(BEFORE, 600, {GROSS: 5, REPORTED_AMOUNT: 600}, AMOUNTS),
    ]
    found = _verify(tmp_path, rule, facts, AMOUNT_TABLE)
    assert _verdicts(found) == {NOW: Verdict.POSSIBLE, BEFORE: Verdict.CONSISTENT}


def test_running_total_is_not_a_mismatch(tmp_path: Path, rule: Rule) -> None:
    """이연법인세 주석은 기타포괄손익의 누계를 같은 항목 이름으로 적기도 한다."""
    facts = [
        _fact(INCOME, 30, YEAR),
        _fact(INCOME, 100, LAST_YEAR),
        _fact(INCOME, 130, YEAR, REPORTED_AMOUNT, AMOUNTS),
        _fact(INCOME, 100, LAST_YEAR, REPORTED_AMOUNT, AMOUNTS),
    ]
    found = _verify(tmp_path, rule, facts, NoteTableSpec({INCOME: []}, BY_AMOUNT))
    assert _verdicts(found) == {YEAR: Verdict.REVIEW, LAST_YEAR: Verdict.CONSISTENT}
    assert "누계" in found[0].reason


def test_same_split_that_adds_up_elsewhere_needs_review(tmp_path: Path, rule: Rule) -> None:
    other = "ifrs-full_OtherIncome"
    fees = "ifrs-full_FeeIncome"
    longer = NoteTableSpec({INCOME: [INTEREST, DIVIDEND, fees]}, name="[D834335a] 긴 표")
    shorter = NoteTableSpec(
        {INCOME: [INTEREST, other]}, role="http://example.com/b", name="[D834335b] 짧은 표"
    )
    now = {INCOME: 100, INTEREST: 60, DIVIDEND: 25, fees: 15, other: 0}
    before = {INCOME: 80, INTEREST: 50, DIVIDEND: 20, fees: 10, other: 30}
    facts = [_fact(c, v, p) for p, vs in ((YEAR, now), (LAST_YEAR, before)) for c, v in vs.items()]
    found = _verify(tmp_path, rule, facts, longer, shorter)
    assert [f.verdict for f in found if str(f.period) == YEAR] == [
        Verdict.CONSISTENT,
        Verdict.REVIEW,
    ]


# 회사가 직접 만든 항목은 잔액을 1년 동안의 금액으로 정의해 둔 일이 있다.
@pytest.mark.parametrize("period", [NOW, YEAR])
def test_difference_reported_elsewhere_in_the_notes_needs_review(
    tmp_path: Path, rule: Rule, period: str
) -> None:
    facts = [
        *_split(NOW, 900, {LAND: 300, BUILDINGS: 550}),
        *GOOD,
        _fact("ifrs-full_Bonds", 50, period, "ifrs-full_OtherMember"),
    ]
    found = _verify(tmp_path, rule, facts, CLASS_TABLE)
    assert _verdicts(found) == {NOW: Verdict.REVIEW, BEFORE: Verdict.CONSISTENT}


def test_discontinued_operations_may_change_what_is_included(tmp_path: Path, rule: Rule) -> None:
    facts = [
        *(_fact(c, v, YEAR) for c, v in ((INCOME, 1003), (INTEREST, 604), (DIVIDEND, 451))),
        *(_fact(c, v, LAST_YEAR) for c, v in ((INCOME, 803), (INTEREST, 502), (DIVIDEND, 301))),
        _fact(DISCONTINUED, 71, YEAR),
    ]
    found = _verify(tmp_path, rule, facts, LINE_TABLE)
    assert "중단영업" in "".join(f.reason for f in found)
    verdicts = {str(f.period): f.verdict for f in found if f.total_concept == INCOME}
    assert verdicts == {YEAR: Verdict.REVIEW, LAST_YEAR: Verdict.CONSISTENT}


def test_same_split_in_two_tables_is_reported_once(tmp_path: Path, rule: Rule) -> None:
    twin = NoteTableSpec({PPE: []}, BY_CLASS, "http://example.com/twin", "[D822105c] 같은 표")
    assert len(_verify(tmp_path, rule, GOOD, CLASS_TABLE, twin)) == 1


def test_items_absent_from_every_note_are_recorded(tmp_path: Path, rule: Rule) -> None:
    (finding,) = _verify(tmp_path, rule, GOOD, LINE_TABLE)
    assert finding.verdict is Verdict.NOT_VERIFIABLE
    assert finding.total_label == "유형자산"


def test_scope_without_statement_items_and_expired_rule(tmp_path: Path, rule: Rule) -> None:
    (finding,) = _verify(tmp_path, rule, GOOD, CLASS_TABLE, statement=["ifrs-full_Else"])
    assert "원화 금액이 없음" in finding.reason
    late = [_fact(PPE, 1, "2027-12-31")]
    expired = rule.model_copy(update={"valid_to": date(2026, 12, 31)})
    (finding,) = _verify(tmp_path, expired, late, CLASS_TABLE)
    assert finding.reason == "규칙의 유효기간 밖"


def test_line_items_are_added_within_their_own_column(tmp_path: Path, rule: Rule) -> None:
    """표가 `공시금액` 열에 적혀 있으면, 다른 표에 실린 구성요소 없는 금액은 섞지 않는다."""
    table = NoteTableSpec({INCOME: [INTEREST, DIVIDEND]}, BY_AMOUNT)
    facts = [
        *(_fact(INCOME, v, p) for v, p in ((100, YEAR), (80, LAST_YEAR))),
        *(
            _fact(c, v, p, REPORTED_AMOUNT, AMOUNTS)
            for c, v, p in (
                (INTEREST, 60, YEAR),
                (DIVIDEND, 40, YEAR),
                (INTEREST, 50, LAST_YEAR),
                (DIVIDEND, 30, LAST_YEAR),
            )
        ),
        *(_fact(c, v, LAST_YEAR) for c, v in ((INTEREST, 50), (DIVIDEND, 30))),
        *(_fact(c, v, YEAR) for c, v in ((INTEREST, 60), (DIVIDEND, 7))),
    ]
    found = _verify(tmp_path, rule, facts, table)
    assert _verdicts(found) == {YEAR: Verdict.CONSISTENT, LAST_YEAR: Verdict.CONSISTENT}


def test_columns_that_hold_another_amount_are_not_added(tmp_path: Path, rule: Rule) -> None:
    """총장부금액 열의 세부는 본문의 순액과 비교하지 않고, 합계 열의 세부만 더한다."""
    table = NoteTableSpec({INCOME: [INTEREST, DIVIDEND]}, BY_AMOUNT)
    net = {INCOME: (100, 80), INTEREST: (60, 50), DIVIDEND: (40, 30)}
    gross = {INCOME: (120, 90), INTEREST: (70, 50), DIVIDEND: (50, 30)}
    facts = [
        _fact(c, v, p, *where)
        for values, where in ((net, ()), (gross, (GROSS, AMOUNTS)))
        for c, amounts in values.items()
        for v, p in zip(amounts, (YEAR, LAST_YEAR), strict=True)
    ]
    found = _verify(tmp_path, rule, facts, table)
    assert _verdicts(found) == {YEAR: Verdict.CONSISTENT, LAST_YEAR: Verdict.CONSISTENT}


def test_column_whose_total_is_the_statement_amount_is_added(tmp_path: Path, rule: Rule) -> None:
    table = NoteTableSpec({INCOME: [INTEREST, DIVIDEND]}, BY_AMOUNT)
    amounts = {INCOME: (100, 80), INTEREST: (60, 50), DIVIDEND: (59, 30)}
    facts = [
        _fact(c, v, p, *where)
        for c, values in amounts.items()
        for v, p in zip(values, (YEAR, LAST_YEAR), strict=True)
        for where in (((), (GROSS, AMOUNTS)) if c == INCOME else ((GROSS, AMOUNTS),))
    ]
    found = _verify(tmp_path, rule, facts, table)
    assert _verdicts(found) == {YEAR: Verdict.POSSIBLE, LAST_YEAR: Verdict.CONSISTENT}


def test_tables_of_the_other_scope_are_not_used(tmp_path: Path, rule: Rule) -> None:
    consolidated = NoteTableSpec(
        {PPE: []}, BY_CLASS, name="[D822100a] 유형자산의 공시 | Disclosure"
    )
    (finding,) = _verify(tmp_path, rule, GOOD, consolidated)
    assert finding.verdict is Verdict.NOT_VERIFIABLE


@pytest.mark.parametrize(
    "name",
    [
        "[D851105a] 비현금거래 | Non-cash",
        "[D822385e] 금융부채의 만기분석 공시 | Maturity",
        "[U800205a] 오류 수정의 영향에 대한 공시 | Errors",
        "[D811005a] 회계정책의 변경 | Changes",
    ],
)
def test_tables_that_do_not_break_down_the_statement_are_not_compared(
    tmp_path: Path, rule: Rule, name: str
) -> None:
    table = NoteTableSpec({PPE: []}, BY_CLASS, name=name)
    facts = [*_split(NOW, 900, {LAND: 300, BUILDINGS: 550}), *GOOD]
    (found,) = _verify(tmp_path, rule, facts, table)
    assert found.verdict is Verdict.NOT_VERIFIABLE


def _reviewed(tmp_path: Path, rule: Rule, facts: Sequence[FactSpec], *tables: NoteTableSpec) -> str:
    """당기가 "검토 필요"인지 보고 이유를 돌려준다."""
    (found,) = [f for f in _verify(tmp_path, rule, facts, *tables) if str(f.period) == NOW]
    assert found.verdict is Verdict.REVIEW
    return found.reason


def test_difference_made_of_two_other_rows_needs_review(tmp_path: Path, rule: Rule) -> None:
    others = ["ifrs-full_Leases", "ifrs-full_Derivatives"]
    table = NoteTableSpec({PPE: [], others[0]: [], others[1]: []}, BY_CLASS)
    rows = [_fact(others[0], 41, NOW, LAND), _fact(others[1], 9, YEAR, LAND)]
    facts = [*_split(NOW, 900, {LAND: 300, BUILDINGS: 550}), *GOOD, *rows]
    assert "두 줄" in _reviewed(tmp_path, rule, facts, table)


def test_subtotal_that_disagrees_with_its_own_details_needs_review(
    tmp_path: Path, rule: Rule
) -> None:
    axes = {CLASSES: {"ifrs-full_PpeMember": [LAND, BUILDINGS], BUILDINGS: [TOOLS]}}
    facts = [*_split(NOW, 900, {LAND: 300, BUILDINGS: 550, TOOLS: 600}), *GOOD]
    assert "중간 합계" in _reviewed(tmp_path, rule, facts, NoteTableSpec({PPE: []}, axes))


def test_split_that_adds_up_with_another_axis_needs_review(tmp_path: Path, rule: Rule) -> None:
    both = [
        FactSpec(
            PPE,
            str(value),
            "0",
            SEPARATE,
            NOW,
            extra_dimension=_fact(PPE, 0, NOW, member).extra_dimension
            + _fact(PPE, 0, NOW, GROSS, AMOUNTS).extra_dimension,
        )
        for member, value in ((LAND, 320), (BUILDINGS, 580))
    ]
    facts = [*_split(NOW, 900, {LAND: 300, BUILDINGS: 550}), *GOOD, *both]
    table = NoteTableSpec({PPE: []}, {**BY_AMOUNT, **BY_CLASS, **BY_SCOPE})
    assert "다른 구분" in _reviewed(tmp_path, rule, facts, table)


def test_two_balances_off_by_the_same_amount_may_be_before_netting(
    tmp_path: Path, rule: Rule
) -> None:
    other = "ifrs-full_CurrentTaxLiabilities"
    table = NoteTableSpec({PPE: [], other: []}, BY_AMOUNT)
    facts = [
        _fact(concept, value + (50 if note and period == NOW else 0), period, *note)
        for concept, value in ((PPE, 900), (other, 700))
        for period in (NOW, BEFORE)
        for note in ((), (REPORTED_AMOUNT, AMOUNTS))
    ]
    found = _verify(tmp_path, rule, facts, table, statement=(PPE, other))
    now = [f for f in found if str(f.period) == NOW]
    assert [f.verdict for f in now] == [Verdict.REVIEW] * 2
    assert "상계" in now[0].reason


def test_column_of_another_axis_that_does_not_add_up_changes_nothing(
    tmp_path: Path, rule: Rule
) -> None:
    pair = (
        _fact(PPE, 0, NOW, LAND).extra_dimension
        + _fact(PPE, 0, NOW, GROSS, AMOUNTS).extra_dimension
    )
    facts = [
        *_split(NOW, 900, {LAND: 300, BUILDINGS: 550}),
        *GOOD,
        FactSpec(PPE, "333", "0", SEPARATE, NOW, extra_dimension=pair),
        FactSpec(PPE, "50", "0", SEPARATE, NOW, extra_dimension=pair, unit="USD"),
    ]
    found = _verify(tmp_path, rule, facts, NoteTableSpec({PPE: []}, {**BY_CLASS, **BY_AMOUNT}))
    assert _verdicts(found) == {NOW: Verdict.POSSIBLE, BEFORE: Verdict.CONSISTENT}


def test_detail_equal_to_the_statement_amount_needs_review(tmp_path: Path, rule: Rule) -> None:
    facts = [*_split(NOW, 900, {LAND: 900, BUILDINGS: 550}), *GOOD]
    assert "하나가 본문 금액과 같아" in _reviewed(tmp_path, rule, facts, CLASS_TABLE)


@pytest.mark.parametrize(
    ("total", "land", "buildings"),
    [
        # 천원 단위로 적은 금액이 섞여 있고 차이가 천원보다 작다.
        (900_555_463, 300_555_000, 600_000_401),
        # 원 단위까지 적은 금액이 몇 원 다르다.
        (900_555_463, 300_555_111, 600_000_348),
    ],
)
def test_rounding_sized_difference_needs_review(
    tmp_path: Path, rule: Rule, total: int, land: int, buildings: int
) -> None:
    facts = [*_split(NOW, total, {LAND: land, BUILDINGS: buildings}), *GOOD]
    assert "단수차이" in _reviewed(tmp_path, rule, facts, CLASS_TABLE)


def test_reconciliation_to_the_old_standard_is_not_a_breakdown(tmp_path: Path, rule: Rule) -> None:
    # 구성요소에 종전 금액과 새 금액이 함께 있어 모두 더하면 아무 금액도 아니다.
    facts = _split(NOW, 900, {LAND: 300, BUILDINGS: 600}, COMPONENTS_AXIS)
    table = NoteTableSpec({PPE: []}, {COMPONENTS_AXIS: {"ifrs-full_All": [LAND, BUILDINGS]}})
    assert set(_verdicts(_verify(tmp_path, rule, facts, table)).values()) == {
        Verdict.NOT_VERIFIABLE
    }
