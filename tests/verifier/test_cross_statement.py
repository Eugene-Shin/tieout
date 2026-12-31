from datetime import date
from pathlib import Path

import pytest

from tests.xbrl_builder import (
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
from worker.verifier.cross_statement import verify_links
from worker.verifier.finding import Cause, Finding, Group, Verdict
from worker.verifier.rule import Check, Rule, Tier, load_rules

RULES = {rule.id: rule for rule in load_rules(ROOT)}
CLOSING = RULES["closing-cash-balance"]
COMPONENTS = RULES["equity-component-balance"]
# 차이를 설명할 수 있으면 "오류"로 확정하지 않는지 보려고 본문 대조를 뺀 같은 규칙.
# 공시 본문 대조는 test_body.py에서 따로 본다.
STRICT_COMPONENTS = COMPONENTS.model_copy(
    update={
        "links": tuple(link.model_copy(update={"body_labels": ()}) for link in COMPONENTS.links)
    }
)
OPENING_CASH_RULE = RULES["opening-cash-balance"]
OPENING_EQUITY_RULE = RULES["opening-equity-balance"]

CLOSING_CASH = "dart_CashAndCashEquivalentsAtEndOfPeriodCf"
OPENING_CASH = "dart_CashAndCashEquivalentsAtBeginningOfPeriodCf"
CASH = "ifrs-full_CashAndCashEquivalents"
OPERATING = "ifrs-full_CashFlowsFromUsedInOperatingActivities"
EQUITY = "ifrs-full_Equity"
RETAINED = "ifrs-full_RetainedEarnings"


def _verify(tmp_path: Path, rule: Rule, *facts: FactSpec) -> tuple[Finding, ...]:
    return verify_links(load_report(build(tmp_path / "r.zip", ReportSpec(facts, []))), rule)


@pytest.mark.parametrize(
    "rule",
    [rule for rule in RULES.values() if rule.check is Check.CROSS_STATEMENT],
    ids=lambda rule: rule.id,
)
@pytest.mark.parametrize("case", ["valid", "violation"])
def test_rule_cases(tmp_path: Path, rule: Rule, case: str) -> None:
    spec, expected = load_case(getattr(rule.tests, case))
    findings = _verify(tmp_path, rule, *spec.facts)
    assert {f.total_label: f.verdict.value for f in findings} == expected


def test_finding_carries_everything_needed_to_recheck(tmp_path: Path) -> None:
    (finding,) = _verify(
        tmp_path, CLOSING, FactSpec(CLOSING_CASH, "57856000000"), FactSpec(CASH, "57850000000")
    )
    assert (finding.rule_id, finding.rule_version) == (CLOSING.id, CLOSING.version)
    assert finding.statement == "현금흐름표 ↔ 재무상태표 - 연결"
    assert (finding.scope, str(finding.period)) == (Scope.CONSOLIDATED, "2025-12-31")
    result = finding.recalculation
    assert result is not None
    assert result.reported == 57_856_000_000
    assert result.computed == 57_850_000_000
    assert result.difference == 6_000_000
    assert result.tolerance == 1_000_000
    assert result.expression == "재무상태표 57,850,000,000"
    assert [e.concept for e in finding.evidence] == [CLOSING_CASH, CASH]
    assert all(e.location.line > 0 for e in finding.evidence)


def test_closing_cash_mismatch_is_not_confirmed(tmp_path: Path) -> None:
    # 기준서가 당좌차월 등으로 생긴 차이를 조정 공시로 허용한다.
    (finding,) = _verify(
        tmp_path, CLOSING, FactSpec(CLOSING_CASH, "9000000"), FactSpec(CASH, "1000000")
    )
    assert CLOSING.tier is Tier.B
    assert finding.verdict is Verdict.POSSIBLE
    assert "문단 8" in finding.reason
    assert (finding.cause, finding.group) == (Cause.COVERAGE, Group.CHECK)


@pytest.mark.parametrize(
    ("cash", "decimals", "verdict"),
    [
        ("41816101000", "-3", Verdict.CONSISTENT),
        ("41816103000", "-3", Verdict.POSSIBLE),
    ],
)
def test_different_units_are_compared_within_rounding(
    tmp_path: Path, cash: str, decimals: str, verdict: Verdict
) -> None:
    (finding,) = _verify(
        tmp_path,
        CLOSING,
        FactSpec(CLOSING_CASH, "41816101299", "0"),
        FactSpec(CASH, cash, decimals),
    )
    assert finding.verdict is verdict


def test_missing_counterpart_is_reported(tmp_path: Path) -> None:
    (finding,) = _verify(tmp_path, CLOSING, FactSpec(CLOSING_CASH, "1000000"))
    assert finding.verdict is Verdict.NOT_VERIFIABLE
    assert finding.missing == (CASH,)
    # 찾은 쪽의 금액은 남긴다.
    assert [e.concept for e in finding.evidence] == [CLOSING_CASH]
    assert [e.value for e in finding.evidence] == [1_000_000]
    assert "재무상태표" in finding.reason


@pytest.mark.parametrize(
    ("amount", "reason"),
    [
        ("85000000", "재무상태표에서 같은 금액을 회사 자체 항목(지배기업주주지분)으로 태깅함"),
        ("80000000", "재무상태표에 이 항목으로 태깅한 금액이 없음"),
    ],
)
def test_amount_tagged_with_a_company_item_is_not_called_absent(
    tmp_path: Path, amount: str, reason: str
) -> None:
    owners = "ifrs-full_EquityAttributableToOwnersOfParentMember"
    own, note = "entity00000001_Owners", "entity00000001_Note"
    facts = []
    for period in ("2024-12-31", "2025-12-31"):
        facts += [
            FactSpec(EQUITY, "85000000", component=owners, period=period),
            FactSpec(EQUITY, "90000000", period=period),
            FactSpec(own, amount, period=period),
            # 재무상태표에 없는 항목은 금액이 같아도 적지 않는다.
            FactSpec(note, "85000000", period=period),
        ]
    labels = {own: "지배기업주주지분", note: "주석 금액"}
    spec = ReportSpec(facts, [RelationSpec(EQUITY, {own: "1"})], labels=labels)
    report = load_report(build(tmp_path / "r.zip", spec))
    found = [
        f for f in verify_links(report, COMPONENTS) if f.period and "지배기업" in f.total_label
    ]
    # 기간마다 사유가 같아야 화면에서 한 줄로 묶을 수 있다.
    assert [(f.verdict, f.reason) for f in found] == [(Verdict.NOT_VERIFIABLE, reason)] * 2
    # 찾은 금액은 결과에 남기고, 그때는 공시에 없는 항목이라고 하지 않는다.
    is_found = amount == "85000000"
    assert [[e.value for e in f.evidence] for f in found] == [[85_000_000] * (1 + is_found)] * 2
    assert [bool(f.missing) for f in found] == [not is_found] * 2


def test_nil_counts_as_missing(tmp_path: Path) -> None:
    (finding,) = _verify(
        tmp_path, CLOSING, FactSpec(CLOSING_CASH, "", nil=True), FactSpec(CASH, "1000000")
    )
    assert finding.verdict is Verdict.NOT_VERIFIABLE
    assert finding.missing == (CLOSING_CASH,)


def test_conflicting_duplicates_are_not_compared(tmp_path: Path) -> None:
    (finding,) = _verify(
        tmp_path,
        CLOSING,
        FactSpec(CLOSING_CASH, "1000000"),
        FactSpec(CASH, "1000000"),
        FactSpec(CASH, "9000000"),
    )
    assert finding.verdict is Verdict.NOT_VERIFIABLE
    assert "서로 다른 값" in finding.reason


def test_link_absent_from_a_reported_scope_is_counted(tmp_path: Path) -> None:
    (finding,) = _verify(tmp_path, CLOSING, FactSpec("ifrs-full_Assets", "1000000"))
    assert (finding.verdict, finding.scope) == (Verdict.NOT_VERIFIABLE, Scope.CONSOLIDATED)
    assert finding.missing == (CLOSING_CASH, CASH)


def test_scopes_are_not_mixed(tmp_path: Path) -> None:
    findings = _verify(
        tmp_path,
        CLOSING,
        FactSpec(CLOSING_CASH, "5000000"),
        FactSpec(CASH, "5000000"),
        FactSpec(CLOSING_CASH, "2000000", member=SEPARATE),
        FactSpec(CASH, "2000000", member=SEPARATE),
    )
    assert [(f.scope, f.verdict) for f in findings] == [
        (Scope.CONSOLIDATED, Verdict.CONSISTENT),
        (Scope.SEPARATE, Verdict.CONSISTENT),
    ]


def test_consolidated_only_components_are_not_expected_in_separate(tmp_path: Path) -> None:
    findings = _verify(
        tmp_path,
        COMPONENTS,
        FactSpec(EQUITY, "3000000", member=SEPARATE, component="ifrs-full_RetainedEarningsMember"),
        FactSpec(RETAINED, "3000000", member=SEPARATE),
    )
    assert {f.total_label: f.verdict for f in findings} == {
        "자본금 기말 잔액": Verdict.NOT_VERIFIABLE,
        "이익잉여금 기말 잔액": Verdict.CONSISTENT,
    }


def test_component_mismatch_needs_the_body(tmp_path: Path) -> None:
    findings = _verify(
        tmp_path,
        COMPONENTS,
        FactSpec(EQUITY, "9000000", component="ifrs-full_RetainedEarningsMember"),
        FactSpec(RETAINED, "3000000"),
    )
    # XBRL만으로는 태깅만 틀린 공시를 실제 불일치와 구분할 수 없다.
    assert COMPONENTS.tier is Tier.B
    (mismatch,) = [f for f in findings if f.verdict is Verdict.POSSIBLE]
    assert mismatch.total_label == "이익잉여금 기말 잔액"


CAPITAL = "ifrs-full_IssuedCapital"
PREMIUM = "ifrs-full_SharePremium"
OTHER_EQUITY = "dart_ElementsOfOtherStockholdersEquity"


@pytest.mark.parametrize(
    ("column", "verdict", "named"),
    [
        ("20259000000", Verdict.POSSIBLE, (PREMIUM,)),
        ("28361000000", Verdict.POSSIBLE, (PREMIUM, OTHER_EQUITY)),
        ("20300000000", Verdict.ERROR, ()),
    ],
)
def test_column_that_bundles_other_lines_is_not_confirmed(
    tmp_path: Path, column: str, verdict: Verdict, named: tuple[str, ...]
) -> None:
    # "납입자본" 열이 자본금으로 태깅되고 주식발행초과금까지 담은 실제 공시가 있다.
    findings = _verify(
        tmp_path,
        STRICT_COMPONENTS,
        FactSpec(EQUITY, column, component="ifrs-full_IssuedCapitalMember"),
        FactSpec(CAPITAL, "8829000000"),
        FactSpec(PREMIUM, "11430000000"),
        FactSpec(OTHER_EQUITY, "8102000000"),
        FactSpec("dart_CapitalSurplus", "1000000"),
        FactSpec("dart_CapitalSurplus", "9000000"),
    )
    (capital,) = [f for f in findings if f.total_label == "자본금 기말 잔액"]
    assert capital.verdict is verdict
    assert tuple(e.concept for e in capital.evidence[2:]) == named
    assert all(concept in capital.reason for concept in named)


POLICY = "dart_IncreaseDecreaseThroughChangesInAccountingPolicies"
CORRECTION = "dart_IncreaseDecreaseThroughCorrectionsOfErrors"


@pytest.mark.parametrize(
    ("adjustments", "start", "verdict"),
    [
        ({POLICY: "1220000000"}, "2024-01-01", Verdict.POSSIBLE),
        ({CORRECTION: "1220000000"}, "2024-01-01", Verdict.POSSIBLE),
        ({POLICY: "1000000000", CORRECTION: "220000000"}, "2024-01-01", Verdict.POSSIBLE),
        ({POLICY: "-1220000000"}, "2024-01-01", Verdict.ERROR),
        ({POLICY: "900000000"}, "2024-01-01", Verdict.ERROR),
        ({POLICY: "1220000000"}, "2023-01-01", Verdict.ERROR),
    ],
)
def test_restated_comparative_is_not_confirmed(
    tmp_path: Path, adjustments: dict[str, str], start: str, verdict: Verdict
) -> None:
    # 자본변동표의 전기 말은 변경 전, 재무상태표의 전기 말은 소급 적용한 금액인 실제 공시가 있다.
    component = "ifrs-full_RetainedEarningsMember"
    findings = _verify(
        tmp_path,
        STRICT_COMPONENTS,
        FactSpec(EQUITY, "-31454000000", period="2023-12-31", component=component),
        FactSpec(RETAINED, "-30234000000", period="2023-12-31"),
        *(
            FactSpec(concept, value, period=f"{start}~{start[:4]}-12-31", component=component)
            for concept, value in adjustments.items()
        ),
    )
    (retained,) = [f for f in findings if f.total_label == "이익잉여금 기말 잔액"]
    assert retained.verdict is verdict
    if verdict is Verdict.POSSIBLE:
        assert "소급" in retained.reason
        assert retained.cause is Cause.COVERAGE
        assert {e.concept for e in retained.evidence[2:]} == set(adjustments)


def test_small_component_difference_stays_an_error(tmp_path: Path) -> None:
    # 원 단위로 100원만 다른 실제 공시 오류. 다른 자본 항목이 있어도 낮추지 않는다.
    findings = _verify(
        tmp_path,
        STRICT_COMPONENTS,
        FactSpec(EQUITY, "142152406912", "0", component="ifrs-full_RetainedEarningsMember"),
        FactSpec(RETAINED, "142152406812", "0"),
        FactSpec(PREMIUM, "11430438371", "0"),
    )
    (retained,) = [f for f in findings if f.total_label == "이익잉여금 기말 잔액"]
    assert retained.verdict is Verdict.ERROR


def test_zero_lines_do_not_widen_the_tolerance(tmp_path: Path) -> None:
    findings = _verify(
        tmp_path,
        STRICT_COMPONENTS,
        FactSpec(EQUITY, "8831000000", component="ifrs-full_IssuedCapitalMember"),
        FactSpec(CAPITAL, "8829000000"),
        FactSpec(PREMIUM, "0"),
        FactSpec(OTHER_EQUITY, "0"),
    )
    (capital,) = [f for f in findings if f.total_label == "자본금 기말 잔액"]
    assert capital.verdict is Verdict.ERROR


def test_opposite_sign_is_not_confirmed(tmp_path: Path) -> None:
    # XBRL 태깅에서 부호만 뒤집힌 경우가 많아 본문 숫자의 오류라고 확정할 수 없다.
    findings = _verify(
        tmp_path,
        STRICT_COMPONENTS,
        FactSpec(EQUITY, "-3000000", component="ifrs-full_RetainedEarningsMember"),
        FactSpec(RETAINED, "3000000"),
    )
    (retained,) = [f for f in findings if f.total_label == "이익잉여금 기말 잔액"]
    assert retained.verdict is Verdict.POSSIBLE
    assert "부호" in retained.reason
    assert retained.cause is Cause.SIGN


@pytest.mark.parametrize(
    ("column", "reason"), [("-3000000", "부호"), ("8000000", PREMIUM), ("9000000", "허용 오차")]
)
def test_possible_mismatch_still_explains_the_difference(
    tmp_path: Path, column: str, reason: str
) -> None:
    findings = _verify(
        tmp_path,
        COMPONENTS,
        FactSpec(EQUITY, column, "0", component="ifrs-full_IssuedCapitalMember"),
        FactSpec(CAPITAL, "3000000", "0"),
        FactSpec(PREMIUM, "5000000", "0"),
    )
    (capital,) = [f for f in findings if f.total_label == "자본금 기말 잔액"]
    assert capital.verdict is Verdict.POSSIBLE
    assert reason in capital.reason


def test_opening_cash_is_compared_with_the_day_before_the_period(tmp_path: Path) -> None:
    # 3분기 보고서: 누적 기간의 시작 전날은 직전 회계연도 말이다.
    (cash,) = _verify(
        tmp_path,
        OPENING_CASH_RULE,
        FactSpec(OPERATING, "1", period="2025-01-01~2025-09-30"),
        FactSpec(OPENING_CASH, "5000000", period="2025-09-30"),
        FactSpec(CLOSING_CASH, "5000000", period="2024-12-31"),
        FactSpec(CLOSING_CASH, "8000000", period="2024-09-30"),
    )
    assert cash.verdict is Verdict.CONSISTENT
    assert cash.recalculation is not None
    assert cash.recalculation.expression == "전기 현금흐름표 5,000,000"


@pytest.mark.parametrize("starts", [[], ["2025-01-01", "2025-07-01"]])
def test_unclear_period_start_is_not_guessed(tmp_path: Path, starts: list[str]) -> None:
    (cash,) = _verify(
        tmp_path,
        OPENING_CASH_RULE,
        *(FactSpec(OPERATING, "1", period=f"{start}~2025-09-30") for start in starts),
        FactSpec(OPENING_CASH, "5000000", period="2025-09-30"),
        FactSpec(CLOSING_CASH, "5000000", period="2024-12-31"),
    )
    assert cash.verdict is Verdict.NOT_VERIFIABLE
    assert "기간의 시작일" in cash.reason


def test_first_reported_period_has_no_prior_closing(tmp_path: Path) -> None:
    (equity,) = _verify(
        tmp_path,
        OPENING_EQUITY_RULE,
        FactSpec("dart_EquityAtBeginningOfPeriod", "7000000", period="2023-01-01~2023-12-31"),
    )
    assert equity.verdict is Verdict.NOT_VERIFIABLE
    assert equity.missing == (EQUITY,)


def test_period_outside_rule_validity_is_not_judged(tmp_path: Path) -> None:
    expired = CLOSING.model_copy(update={"valid_to": date(2025, 6, 30)})
    (finding,) = _verify(
        tmp_path, expired, FactSpec(CLOSING_CASH, "9000000"), FactSpec(CASH, "1000000")
    )
    assert finding.verdict is Verdict.NOT_VERIFIABLE
    assert "유효기간" in finding.reason


def test_skips_scopes_the_rule_does_not_cover(tmp_path: Path) -> None:
    separate_only = CLOSING.model_copy(
        update={"applies_to": CLOSING.applies_to.model_copy(update={"scopes": (Scope.SEPARATE,)})}
    )
    assert _verify(tmp_path, separate_only, FactSpec(CLOSING_CASH, "1"), FactSpec(CASH, "2")) == ()


def test_date_absent_from_the_balance_sheet_is_not_compared(tmp_path: Path) -> None:
    # 전기 말 현금에 작년 같은 분기 말 날짜를 붙인 주석이 있다. 재무상태표의 금액이 아니다.
    now, before = "2025-09-30", "2024-09-30"
    findings = _verify(
        tmp_path,
        CLOSING,
        FactSpec("ifrs-full_Assets", "9000000", period=now),
        FactSpec(CLOSING_CASH, "3000000", period=now),
        FactSpec(CASH, "3000000", period=now),
        FactSpec(CLOSING_CASH, "1000000", period=before),
        FactSpec(CASH, "8000000", period=before),
    )
    by_period = {str(f.period): f for f in findings}
    assert by_period[now].verdict is Verdict.CONSISTENT
    assert by_period[before].verdict is Verdict.NOT_VERIFIABLE
    assert by_period[before].reason == "재무상태표에 실리지 않은 시점"


def test_prior_closing_absent_from_the_balance_sheet_is_not_compared(tmp_path: Path) -> None:
    # 분기·반기의 재무상태표에는 전전기 말이 없고, 주석에만 백만원 단위로 반올림한 자본총계가 있다.
    findings = _verify(
        tmp_path,
        OPENING_EQUITY_RULE,
        FactSpec("ifrs-full_Assets", "9000000", period="2025-09-30"),
        FactSpec("ifrs-full_Assets", "8000000", period="2024-12-31"),
        FactSpec("dart_EquityAtBeginningOfPeriod", "1779602185", period="2024-01-01~2024-09-30"),
        FactSpec("ifrs-full_Equity", "1779602000", period="2023-12-31"),
    )
    assert [f.verdict for f in findings] == [Verdict.NOT_VERIFIABLE]
    assert findings[0].reason == "재무상태표에 실리지 않은 시점"
    assert [e.value for e in findings[0].evidence] == [1_779_602_185]
