"""계산 링크베이스 검증: 보고서가 스스로 선언한 합계가 맞는지 다시 더한다."""

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from itertools import chain, combinations

from worker.parsing.model import (
    CalculationItem,
    CalculationRelation,
    Fact,
    Period,
    Scope,
    XbrlReport,
)
from worker.verifier.finding import Cause, Evidence, Finding, Recalculation, Verdict
from worker.verifier.interval import Interval, sum_intervals, total
from worker.verifier.rule import Rule, Tier

SCOPE_AXIS = "ifrs-full_ConsolidatedAndSeparateFinancialStatementsAxis"
EQUITY_AXIS = "ifrs-full_ComponentsOfEquityAxis"
SCOPE_MEMBERS = {
    Scope.CONSOLIDATED: "ifrs-full_ConsolidatedMember",
    Scope.SEPARATE: "ifrs-full_SeparateMember",
}

MISMATCH_VERDICT = {
    Tier.A: Verdict.ERROR,
    Tier.B: Verdict.ERROR,
    Tier.C: Verdict.POSSIBLE,
    Tier.D: Verdict.REVIEW,
}

# 많이 바꿀수록 금액 오류를 우연히 부호 문제로 볼 위험이 커진다. 실제 공시의 합계
# 15,417개에 자리 바꿈 오류를 넣었을 때 3개까지는 그런 경우가 2건이었다.
_MAX_FLIPPED_SIGNS = 3

OFF_BALANCE_SHEET = "재무상태표에 실리지 않은 시점"

# 역할 번호의 앞자리: D210000·DS220000은 재무상태표, D610000은 자본변동표.
_ROLE = re.compile(r"role-D[A-Z]?([26])")

type FactKey = tuple[str, Period, str]


class Unusable(Exception):
    """값이 있지만 비교에 쓸 수 없다. 메시지가 '검증 불가'의 이유가 된다."""


@dataclass(frozen=True, slots=True)
class Amount:
    fact: Fact
    value: Decimal
    interval: Interval


def verify_calculations(report: XbrlReport, rule: Rule) -> tuple[Finding, ...]:
    """모든 계산 관계를 보고된 모든 기간에 대해 검증한다."""
    findings: list[Finding] = []
    facts_by_scope = {scope: statement_facts(report, scope) for scope in Scope}
    for relation in report.relations:
        if relation.scope is None:
            # 연결·별도를 모르면 어느 값과 비교할지 정할 수 없다. 추측하지 않는다.
            findings.append(
                _not_verifiable(report, rule, relation, None, "연결·별도 구분을 알 수 없음")
            )
            continue
        if relation.scope not in rule.applies_to.scopes:
            continue
        findings.extend(_verify_relation(report, rule, relation, facts_by_scope[relation.scope]))
    return tuple(findings)


def statement_facts(
    report: XbrlReport, scope: Scope, component: str | None = None
) -> dict[FactKey, list[Fact]]:
    """재무제표 본문 값: 연결·별도 외의 다른 차원이 붙지 않은 사실값.

    component를 주면 자본변동표에서 그 자본 구성요소 열의 값을 읽는다.
    """
    dimensions = frozenset({(SCOPE_AXIS, SCOPE_MEMBERS[scope])})
    if component is not None:
        dimensions |= {(EQUITY_AXIS, component)}
    facts: dict[FactKey, list[Fact]] = defaultdict(list)
    for fact in report.facts:
        if fact.context.dimensions == dimensions:
            facts[(fact.concept, fact.context.period, fact.unit)].append(fact)
    return facts


def balance_sheet_periods(facts: Mapping[FactKey, Sequence[Fact]]) -> frozenset[Period]:
    """재무상태표에 실린 시점. 자본과 부채의 총계로 정하고, 없으면 자산총계로 정한다.

    분기·반기의 재무상태표에는 작년 같은 분기 말이 없는데, 그날의 주석 값이 XBRL에 있다.
    자산총계는 부문이나 관계기업 주석에도 나와서 자본과 부채의 총계를 먼저 본다.
    """
    for total_concept in ("ifrs-full_EquityAndLiabilities", "ifrs-full_Assets"):
        if periods := frozenset(period for concept, period, _ in facts if concept == total_concept):
            return periods
    return frozenset()


def _shown_periods(
    report: XbrlReport, relation: CalculationRelation, facts: dict[FactKey, list[Fact]]
) -> tuple[frozenset[Period], str]:
    """관계가 속한 재무제표에 실린 기간과, 실리지 않은 기간에 적을 이유. 모르면 비어 있다."""
    role = _ROLE.search(relation.role_uri)
    if role is None or relation.scope is None:
        return frozenset(), ""
    if role[1] == "2":
        return balance_sheet_periods(facts), OFF_BALANCE_SHEET
    # 자본변동표는 누적 기간만 싣는데, 손익계산서의 3개월 금액이 같은 이름으로 XBRL에 있다.
    scope = (SCOPE_AXIS, SCOPE_MEMBERS[relation.scope])
    columns = (
        fact.context
        for fact in report.facts
        if len(fact.context.dimensions) == 2 and scope in fact.context.dimensions
    )
    periods = frozenset(c.period for c in columns if EQUITY_AXIS in dict(c.dimensions))
    return periods, "자본변동표에 실리지 않은 기간"


def _verify_relation(
    report: XbrlReport,
    rule: Rule,
    relation: CalculationRelation,
    facts: dict[FactKey, list[Fact]],
) -> list[Finding]:
    concepts = {relation.total, *(item.concept for item in relation.items)}
    bindings = sorted(
        {(period, unit) for concept, period, unit in facts if concept in concepts},
        key=lambda binding: (str(binding[0]), binding[1]),
    )
    if not bindings:
        return [_not_verifiable(report, rule, relation, None, "합계와 세부 항목이 모두 없음")]
    shown, absent = _shown_periods(report, relation, facts)
    return _doubt_relation(
        [
            _not_verifiable(report, rule, relation, period, absent)
            if shown and period not in shown
            else _verify_binding(report, rule, relation, facts, period, unit)
            for period, unit in bindings
        ]
    )


def _doubt_relation(findings: list[Finding]) -> list[Finding]:
    """맞는 기간이 하나도 없으면 숫자보다 선언된 관계가 틀렸을 수 있어 확정하지 않는다.

    세전이익의 세부 항목에 당기순이익을 넣는 식으로 관계를 잘못 선언한 공시가 있다.
    한 기간이라도 맞으면 관계는 옳다고 보고 나머지 기간의 불일치를 그대로 둔다.
    """
    compared = [finding for finding in findings if finding.recalculation is not None]
    if any(finding.verdict is Verdict.CONSISTENT for finding in compared):
        return findings
    if len({finding.period for finding in compared}) == 1:
        situation = "합계가 맞지 않고 비교할 수 있는 기간이 하나뿐임"
    else:
        situation = "비교한 모든 기간에서 합계가 맞지 않음"
    reason = f"{situation}. 계산 관계가 잘못 선언된 것일 수 있음"
    return [
        replace(f, verdict=Verdict.POSSIBLE, reason=reason, cause=Cause.RELATION)
        if f.verdict is Verdict.ERROR
        else f
        for f in findings
    ]


def _verify_binding(
    report: XbrlReport,
    rule: Rule,
    relation: CalculationRelation,
    facts: dict[FactKey, list[Fact]],
    period: Period,
    unit: str,
) -> Finding:
    try:
        reported = amount_of(facts.get((relation.total, period, unit), ()))
        items = [(i, amount_of(facts.get((i.concept, period, unit), ()))) for i in relation.items]
    except Unusable as problem:
        return _not_verifiable(report, rule, relation, period, str(problem))

    present = [(item, amount) for item, amount in items if amount is not None]
    missing = tuple(item.concept for item, amount in items if amount is None)
    if reported is None:
        found = _not_verifiable(report, rule, relation, period, "합계 항목이 없음", missing)
        parts = (_evidence(report, a.fact, item.weight, a.value) for item, a in present)
        return replace(found, evidence=tuple(parts))
    if not present:
        return _not_verifiable(report, rule, relation, period, "세부 항목이 모두 없음", missing)

    interval = sum_intervals(amount.interval.scaled(item.weight) for item, amount in present)
    computed = total(amount.value * item.weight for item, amount in present)
    difference = total((reported.value, -computed))
    recalculation = Recalculation(
        reported=reported.value,
        computed=computed,
        difference=difference,
        tolerance=total((reported.interval.half_width, interval.half_width)),
        expression=sum_expression(
            [(item.weight, amount.value) for item, amount in present], computed
        ),
    )
    consistent = reported.interval.overlaps(interval)
    flipped = () if consistent else _flipped_signs(relation.total, present, recalculation)
    verdict, reason = _judge(rule, consistent, missing, [report.label(c) for c in flipped])
    return Finding(
        rule_id=rule.id,
        rule_version=rule.version,
        verdict=verdict,
        statement=relation.role_name,
        scope=relation.scope,
        period=period,
        total_concept=relation.total,
        total_label=report.label(relation.total),
        reason=reason,
        recalculation=recalculation,
        evidence=(
            _evidence(report, reported.fact, Decimal(1), reported.value),
            *(_evidence(report, a.fact, item.weight, a.value) for item, a in present),
        ),
        missing=missing,
        cause=None if consistent else Cause.SIGN if flipped else Cause.AMOUNT,
    )


def _flipped_signs(
    total_concept: str,
    present: Sequence[tuple[CalculationItem, Amount]],
    result: Recalculation,
) -> tuple[str, ...]:
    """부호를 바꾸면 차이가 없어지는 항목. 없으면 빈 튜플.

    본문의 금액은 맞고 XBRL 값의 부호만 계산 관계와 반대로 적힌 공시가 있다.
    """
    reported_term = (total_concept, -result.reported)
    terms = [
        *((item.concept, amount.value * item.weight) for item, amount in present),
        reported_term,
    ]
    # 허용 오차 안의 값은 부호를 바꿔도 차이를 설명하지 못한다.
    candidates = [term for term in terms if abs(term[1]) > result.tolerance]
    few = (c for n in range(1, _MAX_FLIPPED_SIGNS + 1) for c in combinations(candidates, n))
    # 차감 항목을 모두 음수로 적었거나 가중치를 모두 무시한 공시. 항목이 많아도 원인은 하나다.
    deducted = [
        (item.concept, amount.value * item.weight) for item, amount in present if item.weight < 0
    ]
    negative = [term for term in deducted if term[1] > 0]
    whole = ((*group, *extra) for group in (negative, deducted) for extra in ((), (reported_term,)))
    for chosen in chain(few, whole):
        change = total(2 * value for _, value in chosen)
        if abs(total((result.difference, change))) <= result.tolerance:
            return tuple(concept for concept, _ in chosen)
    return ()


def _judge(
    rule: Rule, consistent: bool, missing: tuple[str, ...], flipped: Sequence[str]
) -> tuple[Verdict, str]:
    if consistent:
        return Verdict.CONSISTENT, "합계가 허용 오차 안에서 맞음"
    verdict = MISMATCH_VERDICT[rule.tier]
    if flipped:
        # 금액이 아니라 태깅의 부호 문제일 수 있으므로 확정하지 않는다.
        reason = f"부호를 바꾸면 합계가 맞음: {', '.join(flipped)}"
        return Verdict.POSSIBLE if verdict is Verdict.ERROR else verdict, reason
    if missing and verdict is Verdict.ERROR:
        # 빠진 항목이 차이의 원인일 수 있으므로 확정하지 않는다.
        return Verdict.POSSIBLE, f"합계가 맞지 않지만 세부 항목 {len(missing)}개가 없음"
    return verdict, "합계가 허용 오차를 넘어 맞지 않음"


def amount_of(facts: Sequence[Fact]) -> Amount | None:
    """같은 항목이 여러 번 보고되면 구간의 교집합을 쓰고, 서로 어긋나면 쓰지 않는다."""
    if all(fact.value is None for fact in facts):
        return None
    result: Amount | None = None
    for fact in facts:
        if fact.value is None:
            raise Unusable(f"{fact.concept}: 같은 항목에 값과 빈 값이 함께 보고됨")
        if fact.precision is None:
            raise Unusable(f"{fact.concept}: 정밀도(decimals)가 없어 허용 오차를 정할 수 없음")
        interval = Interval.of(fact.value, fact.precision)
        if result is None:
            result = Amount(fact, fact.value, interval)
            continue
        shared = result.interval.intersection(interval)
        if shared is None:
            raise Unusable(f"{fact.concept}: 같은 항목이 서로 다른 값으로 보고됨")
        more_precise = interval.half_width < result.interval.half_width
        base = fact if more_precise else result.fact
        result = Amount(base, fact.value if more_precise else result.value, shared)
    return result


def sum_expression(terms: Sequence[tuple[Decimal, Decimal]], computed: Decimal) -> str:
    parts: list[str] = []
    for weight, value in terms:
        sign = "-" if weight < 0 else "+"
        factor = "" if abs(weight) == 1 else f"{abs(weight)}×"
        number = f"({value:,f})" if value < 0 else f"{value:,f}"
        parts.append(f"{sign} {factor}{number}")
    return f"{' '.join(parts).removeprefix('+ ')} = {computed:,f}"


def _evidence(report: XbrlReport, fact: Fact, weight: Decimal, value: Decimal) -> Evidence:
    return Evidence(fact.concept, report.label(fact.concept), weight, value, fact.location)


def _not_verifiable(
    report: XbrlReport,
    rule: Rule,
    relation: CalculationRelation,
    period: Period | None,
    reason: str,
    missing: tuple[str, ...] = (),
) -> Finding:
    return Finding(
        rule_id=rule.id,
        rule_version=rule.version,
        verdict=Verdict.NOT_VERIFIABLE,
        statement=relation.role_name,
        scope=relation.scope,
        period=period,
        total_concept=relation.total,
        total_label=report.label(relation.total),
        reason=reason,
        missing=missing,
    )
