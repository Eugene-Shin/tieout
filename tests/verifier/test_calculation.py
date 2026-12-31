from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path

import pytest

from tests.xbrl_builder import (
    ROLE,
    ROOT,
    SEPARATE,
    FactSpec,
    RelationSpec,
    ReportSpec,
    build,
    load_case,
)
from worker.parsing.model import Scope
from worker.parsing.xbrl import load_report
from worker.verifier.calculation import verify_calculations
from worker.verifier.finding import Cause, Finding, Group, Verdict
from worker.verifier.rule import Rule, Tier, load_rules

ASSETS, CURRENT, NONCURRENT = (
    "ifrs-full_Assets",
    "ifrs-full_CurrentAssets",
    "ifrs-full_NoncurrentAssets",
)
RELATION = RelationSpec(ASSETS, {CURRENT: "1", NONCURRENT: "1"})


@pytest.fixture
def rule() -> Rule:
    (found,) = [r for r in load_rules(ROOT) if r.id == "xbrl-calculation-linkbase"]
    return found


def _verify(tmp_path: Path, rule: Rule, spec: ReportSpec) -> tuple[Finding, ...]:
    return verify_calculations(load_report(build(tmp_path / "r.zip", spec)), rule)


def _facts(total: str, current: str | None, noncurrent: str | None) -> list[FactSpec]:
    values = {ASSETS: total, CURRENT: current, NONCURRENT: noncurrent}
    return [FactSpec(concept, value) for concept, value in values.items() if value is not None]


def _verify_after_consistent_year(
    tmp_path: Path, rule: Rule, facts: list[FactSpec], labels: Mapping[str, str] | None = None
) -> Finding:
    """전기 합계가 맞아 계산 관계를 믿을 수 있을 때의 당기 판정."""
    values = {ASSETS: "1352000000", CURRENT: "601000000", NONCURRENT: "751000000"}
    previous = [FactSpec(concept, value, period="2024-12-31") for concept, value in values.items()]
    spec = ReportSpec([*previous, *facts], [RELATION], labels=labels or {})
    before, after = _verify(tmp_path, rule, spec)
    assert before.verdict is Verdict.CONSISTENT
    return after


@pytest.mark.parametrize("case", ["valid", "violation"])
def test_rule_cases(tmp_path: Path, rule: Rule, case: str) -> None:
    spec, expected = load_case(getattr(rule.tests, case))
    findings = _verify(tmp_path, rule, spec)
    assert {f.total_concept: f.verdict.value for f in findings} == expected


def test_error_carries_everything_needed_to_recheck(tmp_path: Path, rule: Rule) -> None:
    facts = _facts("1532000000", "601000000", "751000000")
    finding = _verify_after_consistent_year(tmp_path, rule, facts, labels={ASSETS: "자산"})

    assert finding.verdict is Verdict.ERROR
    assert (finding.rule_id, finding.rule_version) == (rule.id, rule.version)
    assert (finding.total_label, finding.scope) == ("자산", Scope.CONSOLIDATED)
    result = finding.recalculation
    assert result is not None
    assert result.difference == 180_000_000
    assert result.tolerance == 1_500_000
    assert result.expression == "601,000,000 + 751,000,000 = 1,352,000,000"
    assert [e.concept for e in finding.evidence] == [ASSETS, CURRENT, NONCURRENT]
    assert all(e.location.line > 0 for e in finding.evidence)


@pytest.mark.parametrize(
    ("total", "verdict"),
    [("1353000000", Verdict.CONSISTENT), ("1354000000", Verdict.ERROR)],
)
def test_rounding_boundary(tmp_path: Path, rule: Rule, total: str, verdict: Verdict) -> None:
    # 백만원 단위 항목 2개와 합계 1개의 허용 오차는 1.5백만원이다.
    facts = _facts(total, "601000000", "751000000")
    finding = _verify_after_consistent_year(tmp_path, rule, facts)
    assert finding.verdict is verdict


def test_mismatch_with_missing_item_is_not_confirmed(tmp_path: Path, rule: Rule) -> None:
    facts = _facts("1352000000", "601000000", None)
    (finding,) = _verify(tmp_path, rule, ReportSpec(facts, [RELATION]))
    assert finding.verdict is Verdict.POSSIBLE
    assert finding.missing == (NONCURRENT,)


@pytest.mark.parametrize(
    ("total", "current", "noncurrent", "flipped"),
    [
        ("150000000", "601000000", "751000000", "유동자산"),
        ("-1352000000", "601000000", "751000000", "자산"),
    ],
)
def test_sign_only_mismatch_is_not_confirmed(
    tmp_path: Path, rule: Rule, total: str, current: str, noncurrent: str, flipped: str
) -> None:
    # 실제 공시에서 본문 금액은 맞고 XBRL 값의 부호만 반대인 경우가 많다.
    labels = {ASSETS: "자산", CURRENT: "유동자산", NONCURRENT: "비유동자산"}
    facts = _facts(total, current, noncurrent)
    (finding,) = _verify(tmp_path, rule, ReportSpec(facts, [RELATION], labels=labels))
    assert finding.verdict is Verdict.POSSIBLE
    assert finding.reason == f"부호를 바꾸면 합계가 맞음: {flipped}"
    assert (finding.cause, finding.group) == (Cause.SIGN, Group.XBRL)


def test_two_wrong_signs_are_not_confirmed(tmp_path: Path, rule: Rule) -> None:
    other = "ifrs-full_OtherAssets"
    relation = RelationSpec(ASSETS, {CURRENT: "1", NONCURRENT: "1", other: "1"})
    facts = [*_facts("1452000000", "-601000000", "-751000000"), FactSpec(other, "100000000")]
    (finding,) = _verify(tmp_path, rule, ReportSpec(facts, [relation]))
    assert finding.verdict is Verdict.POSSIBLE
    assert finding.reason == f"부호를 바꾸면 합계가 맞음: {CURRENT}, {NONCURRENT}"


@pytest.mark.parametrize(
    ("total", "sign", "names_total"), [("1718000000", "-", False), ("-2766000000", "", True)]
)
def test_all_deducted_items_with_the_same_wrong_sign_are_not_confirmed(
    tmp_path: Path, rule: Rule, total: str, sign: str, names_total: bool
) -> None:
    # 차감 항목의 부호를 모두 반대로 적었다. 개수는 많아도 원인은 하나다.
    added = {f"ifrs-full_Added{n}": value for n, value in enumerate((1013, 307, 419, 503))}
    deducted = {f"ifrs-full_Deducted{n}": value for n, value in enumerate((101, 113, 137, 173))}
    relation = RelationSpec(ASSETS, dict.fromkeys(added, "1") | dict.fromkeys(deducted, "-1"))
    facts = [
        FactSpec(ASSETS, total),
        *(FactSpec(concept, f"{value}000000") for concept, value in added.items()),
        *(FactSpec(concept, f"{sign}{value}000000") for concept, value in deducted.items()),
    ]
    (finding,) = _verify(tmp_path, rule, ReportSpec(facts, [relation]))
    assert finding.verdict is Verdict.POSSIBLE
    expected = [*deducted, ASSETS] if names_total else [*deducted]
    assert finding.reason == f"부호를 바꾸면 합계가 맞음: {', '.join(expected)}"


def test_sign_of_a_value_within_tolerance_explains_nothing(tmp_path: Path, rule: Rule) -> None:
    # 1백만원 항목의 부호는 허용 오차(1.5백만원) 안이라 차이의 원인으로 볼 수 없다.
    facts = _facts("603000000", "600000000", "1000000")
    finding = _verify_after_consistent_year(tmp_path, rule, facts)
    assert finding.verdict is Verdict.ERROR


@pytest.mark.parametrize(
    ("facts", "reason"),
    [
        ([FactSpec(CURRENT, "1000000")], "합계 항목이 없음"),
        ([FactSpec(ASSETS, "1000000")], "세부 항목이 모두 없음"),
        ([FactSpec("ifrs-full_Revenue", "1000000")], "합계와 세부 항목이 모두 없음"),
        ([FactSpec(ASSETS, "", nil=True), FactSpec(CURRENT, "1000000")], "합계 항목이 없음"),
        ([FactSpec(ASSETS, "1", None), FactSpec(CURRENT, "1000000")], "정밀도"),
        ([FactSpec(ASSETS, "1000000"), FactSpec(ASSETS, "9000000")], "서로 다른 값"),
        ([FactSpec(ASSETS, "1000000"), FactSpec(ASSETS, "", nil=True)], "빈 값"),
    ],
)
def test_unusable_input_is_reported(
    tmp_path: Path, rule: Rule, facts: list[FactSpec], reason: str
) -> None:
    (finding,) = _verify(tmp_path, rule, ReportSpec(facts, [RELATION]))
    assert finding.verdict is Verdict.NOT_VERIFIABLE
    assert reason in finding.reason


def test_parts_without_a_total_are_kept(tmp_path: Path, rule: Rule) -> None:
    """합계가 없어도 세부 금액은 남겨 사람이 더해 볼 수 있게 한다."""
    facts = [FactSpec(CURRENT, "1000000"), FactSpec(NONCURRENT, "2000000")]
    (finding,) = _verify(tmp_path, rule, ReportSpec(facts, [RELATION]))
    assert finding.verdict is Verdict.NOT_VERIFIABLE
    assert [e.concept for e in finding.evidence] == [CURRENT, NONCURRENT]
    assert [e.value for e in finding.evidence] == [1_000_000, 2_000_000]


@pytest.mark.parametrize("precise_first", [True, False])
def test_consistent_duplicates_use_the_more_precise_value(
    tmp_path: Path, rule: Rule, precise_first: bool
) -> None:
    duplicates = [FactSpec(ASSETS, "1352400000", "0"), FactSpec(ASSETS, "1352000000")]
    if not precise_first:
        duplicates.reverse()
    facts = [*duplicates, FactSpec(CURRENT, "601000000"), FactSpec(NONCURRENT, "751000000")]
    (finding,) = _verify(tmp_path, rule, ReportSpec(facts, [RELATION]))
    assert finding.recalculation is not None
    assert finding.recalculation.reported == 1_352_400_000
    assert finding.verdict is Verdict.CONSISTENT


def _by_period(tmp_path: Path, rule: Rule, reported: dict[str, str]) -> dict[str, Finding]:
    facts = [
        FactSpec(concept, value, period=instant)
        for instant, total in reported.items()
        for concept, value in {ASSETS: total, CURRENT: "601000000", NONCURRENT: "751000000"}.items()
    ]
    findings = _verify(tmp_path, rule, ReportSpec(facts, [RELATION]))
    return {str(finding.period): finding for finding in findings}


def test_mismatch_in_every_period_points_at_the_relation(tmp_path: Path, rule: Rule) -> None:
    found = _by_period(tmp_path, rule, {"2024-12-31": "1532000000", "2025-12-31": "1777000000"})
    assert {f.verdict for f in found.values()} == {Verdict.POSSIBLE}
    assert "모든 기간" in found["2025-12-31"].reason
    assert found["2025-12-31"].recalculation is not None


def test_mismatch_in_the_only_period_is_not_confirmed(tmp_path: Path, rule: Rule) -> None:
    found = _by_period(tmp_path, rule, {"2025-12-31": "1777000000"})
    assert found["2025-12-31"].verdict is Verdict.POSSIBLE
    assert "하나뿐" in found["2025-12-31"].reason
    assert "계산 관계가 잘못 선언된 것일 수 있음" in found["2025-12-31"].reason
    assert (found["2025-12-31"].cause, found["2025-12-31"].group) == (Cause.RELATION, Group.XBRL)
    assert found["2025-12-31"].recalculation is not None


def test_a_period_that_cannot_be_compared_does_not_confirm_an_error(
    tmp_path: Path, rule: Rule
) -> None:
    # 전기는 합계가 없어 비교하지 못한다. 관계가 맞는지 보여 주는 기간이 아니다.
    facts = [
        FactSpec(CURRENT, "601000000", period="2024-12-31"),
        *_facts("1777000000", "601000000", "751000000"),
    ]
    before, after = _verify(tmp_path, rule, ReportSpec(facts, [RELATION]))
    assert before.verdict is Verdict.NOT_VERIFIABLE
    assert after.verdict is Verdict.POSSIBLE
    assert "하나뿐" in after.reason


def test_mismatch_in_one_of_the_periods_stays_an_error(tmp_path: Path, rule: Rule) -> None:
    found = _by_period(tmp_path, rule, {"2024-12-31": "1352000000", "2025-12-31": "1777000000"})
    assert found["2024-12-31"].verdict is Verdict.CONSISTENT
    assert found["2025-12-31"].verdict is Verdict.ERROR


def test_does_not_mix_scopes_or_note_dimensions(tmp_path: Path, rule: Rule) -> None:
    note = (
        '<xbrldi:explicitMember dimension="ifrs-full:MeasurementAxis">'
        "ifrs-full:AtFairValueMember</xbrldi:explicitMember>"
    )
    facts = [
        *_facts("1352000000", "601000000", "751000000"),
        FactSpec(ASSETS, "7000000", member=SEPARATE),
        FactSpec(ASSETS, "9000000", extra_dimension=note),
    ]
    (finding,) = _verify(tmp_path, rule, ReportSpec(facts, [RELATION]))
    assert finding.verdict is Verdict.CONSISTENT


def test_unknown_scope_is_not_guessed(tmp_path: Path, rule: Rule) -> None:
    spec = ReportSpec(_facts("1", "1", None), [RELATION], roles={ROLE: "주석"})
    (finding,) = _verify(tmp_path, rule, spec)
    assert finding.verdict is Verdict.NOT_VERIFIABLE


def test_skips_scopes_the_rule_does_not_cover(tmp_path: Path, rule: Rule) -> None:
    separate_only = rule.model_copy(
        update={"applies_to": rule.applies_to.model_copy(update={"scopes": (Scope.SEPARATE,)})}
    )
    assert _verify(tmp_path, separate_only, ReportSpec(_facts("1", "1", None), [RELATION])) == ()


@pytest.mark.parametrize(
    ("tier", "verdict"),
    [
        (Tier.A, Verdict.ERROR),
        (Tier.B, Verdict.ERROR),
        (Tier.C, Verdict.POSSIBLE),
        (Tier.D, Verdict.REVIEW),
    ],
)
def test_tier_decides_the_verdict(tmp_path: Path, rule: Rule, tier: Tier, verdict: Verdict) -> None:
    facts = _facts("9000000000", "601000000", "751000000")
    changed = rule.model_copy(update={"tier": tier})
    finding = _verify_after_consistent_year(tmp_path, changed, facts)
    assert finding.verdict is verdict


def test_expression_shows_weights_and_signs(tmp_path: Path, rule: Rule) -> None:
    relation = RelationSpec(ASSETS, {CURRENT: "-1", NONCURRENT: "0.5"})
    facts = _facts("-4000000", "3000000", "-2000000")
    (finding,) = _verify(tmp_path, rule, ReportSpec(facts, [relation]))
    assert finding.recalculation is not None
    assert finding.recalculation.expression == "- 3,000,000 + 0.5×(-2,000,000) = -4,000,000.0"
    assert finding.recalculation.computed == Decimal(-4_000_000)


EQUITY = "ifrs-full_Equity"
CAPITAL, RETAINED = "ifrs-full_IssuedCapital", "ifrs-full_RetainedEarnings"
TOTAL_INCOME, PROFIT, TRANSLATION = (
    "ifrs-full_ComprehensiveIncome",
    "ifrs-full_ProfitLoss",
    "ifrs-full_OtherComprehensiveIncomeNetOfTaxExchangeDifferencesOnTranslation",
)
CHANGES_ROLE = "http://dart.fss.or.kr/role/ifrs/dart_2024-06-30_role-D610000"
CHANGES = "[D610000] 자본변동표 - 연결 | Statement - Consolidated"


def test_date_absent_from_the_balance_sheet_is_not_verified(tmp_path: Path, rule: Rule) -> None:
    # 분기보고서의 재무상태표에는 작년 같은 분기 말이 없다.
    # 그날의 자본은 자본변동표, 자본금은 주석의 값이다.
    now, before = "2025-09-30", "2024-09-30"
    spec = ReportSpec(
        [
            FactSpec(ASSETS, "9000000", period=now),
            FactSpec(EQUITY, "5000000", period=now),
            FactSpec(CAPITAL, "2000000", period=now),
            FactSpec(RETAINED, "3000000", period=now),
            FactSpec(EQUITY, "4000000", period=before),
            FactSpec(CAPITAL, "2000000", period=before),
        ],
        [RelationSpec(EQUITY, {CAPITAL: "1", RETAINED: "1"})],
    )
    findings = {str(f.period): f for f in _verify(tmp_path, rule, spec)}
    assert findings[now].verdict is Verdict.CONSISTENT
    assert findings[before].verdict is Verdict.NOT_VERIFIABLE
    assert findings[before].reason == "재무상태표에 실리지 않은 시점"


def test_total_assets_in_a_note_do_not_show_the_date(tmp_path: Path, rule: Rule) -> None:
    # 부문 주석에 작년 같은 분기 말의 자산총계와 비유동자산이 있는 분기보고서가 있다.
    now, before = "2025-03-31", "2024-03-31"
    spec = ReportSpec(
        [
            FactSpec("ifrs-full_EquityAndLiabilities", "9000000", period=now),
            FactSpec(ASSETS, "9000000", period=now),
            FactSpec(CURRENT, "4000000", period=now),
            FactSpec(NONCURRENT, "5000000", period=now),
            FactSpec(ASSETS, "8000000", period=before),
            FactSpec(NONCURRENT, "5000000", period=before),
        ],
        [RELATION],
    )
    findings = {str(f.period): f.verdict for f in _verify(tmp_path, rule, spec)}
    assert findings == {now: Verdict.CONSISTENT, before: Verdict.NOT_VERIFIABLE}


def test_quarter_absent_from_the_changes_in_equity_is_not_verified(
    tmp_path: Path, rule: Rule
) -> None:
    # 자본변동표는 누적 기간만 싣는다. 같은 이름의 3개월 금액은 손익계산서의 값이다.
    year, quarter = "2025-01-01~2025-09-30", "2025-07-01~2025-09-30"
    column = "ifrs-full_RetainedEarningsMember"
    spec = ReportSpec(
        [
            FactSpec(PROFIT, "5000000", period=year, component=column),
            FactSpec(TOTAL_INCOME, "6000000", period=year),
            FactSpec(PROFIT, "5000000", period=year),
            FactSpec(TRANSLATION, "1000000", period=year),
            FactSpec(TOTAL_INCOME, "9000000", period=quarter),
            FactSpec(PROFIT, "2000000", period=quarter),
        ],
        [RelationSpec(TOTAL_INCOME, {PROFIT: "1", TRANSLATION: "1"}, role=CHANGES_ROLE)],
        roles={CHANGES_ROLE: CHANGES},
    )
    findings = {str(f.period): f for f in _verify(tmp_path, rule, spec)}
    assert findings[year].verdict is Verdict.CONSISTENT
    assert findings[quarter].verdict is Verdict.NOT_VERIFIABLE
    assert findings[quarter].reason == "자본변동표에 실리지 않은 기간"
