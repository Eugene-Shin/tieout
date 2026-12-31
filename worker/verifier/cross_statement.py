"""표 간 연결 검증: 서로 다른 재무제표에 실린 같은 금액이 일치하는지 본다."""

from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from itertools import combinations

from worker.parsing.body import FilingBody
from worker.parsing.model import Fact, Period, Scope, XbrlReport
from worker.verifier.body import confirm_with_body
from worker.verifier.calculation import (
    MISMATCH_VERDICT,
    OFF_BALANCE_SHEET,
    Amount,
    FactKey,
    Unusable,
    amount_of,
    balance_sheet_periods,
    statement_facts,
)
from worker.verifier.finding import Cause, Evidence, Finding, Recalculation, Verdict
from worker.verifier.interval import sum_intervals, total
from worker.verifier.rule import CompareAt, Link, Rule, StatementItem

type _Facts = dict[FactKey, list[Fact]]


def verify_links(
    report: XbrlReport, rule: Rule, body: FilingBody | None = None
) -> tuple[Finding, ...]:
    """모든 연결을 보고된 모든 기간에 대해 검증한다. 보고서에 없는 재무제표 범위는 건너뛴다.

    body_labels가 있는 연결은 공시 본문에서도 확인된 불일치만 "오류"로 둔다.
    """
    findings: list[Finding] = []
    for scope in rule.applies_to.scopes:
        statements = statement_facts(report, scope)
        if not statements:
            continue
        for link in rule.links:
            if not link.scopes or scope in link.scopes:
                findings.extend(
                    confirm_with_body(finding, rule, link, body)
                    for finding in _verify_link(report, rule, link, scope, statements)
                )
    return tuple(findings)


def _verify_link(
    report: XbrlReport, rule: Rule, link: Link, scope: Scope, body: _Facts
) -> list[Finding]:
    left = _facts_of(report, link.left, scope, body)
    right = _facts_of(report, link.right, scope, body)
    bindings = {(period, unit) for concept, period, unit in left if concept == link.left.concept}
    if link.right_at is CompareAt.SAME:
        bindings |= {(p, unit) for concept, p, unit in right if concept == link.right.concept}
    if not bindings:
        missing = (link.left.concept, link.right.concept)
        return [_not_verifiable(rule, link, scope, None, "비교할 두 항목이 모두 없음", missing)]
    return [
        _verify_binding(report, rule, link, scope, period, unit, (body, left, right))
        for period, unit in sorted(bindings, key=lambda b: (str(b[0]), b[1]))
    ]


def _facts_of(report: XbrlReport, item: StatementItem, scope: Scope, body: _Facts) -> _Facts:
    return statement_facts(report, scope, item.component) if item.component else body


def _verify_binding(
    report: XbrlReport,
    rule: Rule,
    link: Link,
    scope: Scope,
    period: Period,
    unit: str,
    facts: tuple[_Facts, _Facts, _Facts],
) -> Finding:
    body, left_facts, right_facts = facts
    if not rule.is_valid_on(period.end):
        return _not_verifiable(rule, link, scope, period, "규칙의 유효기간 밖")
    try:
        right_period = _right_period(link, period, body)
        shown = balance_sheet_periods(body)
        is_shown = link.right.statement != "재무상태표" or not shown or right_period in shown
        left = amount_of(left_facts.get((link.left.concept, period, unit), ()))
        found_right = right_facts.get((link.right.concept, right_period, unit), ())
        right = amount_of(found_right) if is_shown else None
    except Unusable as problem:
        return _not_verifiable(rule, link, scope, period, str(problem))
    if not is_shown:
        found = _not_verifiable(rule, link, scope, period, OFF_BALANCE_SHEET)
        return replace(found, evidence=(_evidence(report, left),) if left else ())
    if left is None:
        reason = f"{link.left.statement}에 값이 없음"
        return _not_verifiable(rule, link, scope, period, reason, (link.left.concept,))
    if right is None:
        reason = f"{_right_name(link)}에 {right_period} 값이 없음"
        found = _not_verifiable(rule, link, scope, period, reason, (link.right.concept,))
        return replace(found, evidence=(_evidence(report, left),))

    verdict, reason, cause = _judge(rule, left, right)
    explained: tuple[Amount, ...] = ()
    if verdict is not Verdict.CONSISTENT:
        lines = _amounts(right_facts, link.may_include, right_period, unit)
        restatements = _restatements(left_facts, rule.restated_by, period, unit)
        if explained := _bridging(left, right, lines):
            verdict, cause = _unconfirmed(verdict), Cause.COVERAGE
            reason = (
                f"차이가 {_names(report, explained)} 금액과 같음. "
                f"{link.left.statement}의 열이 함께 담은 것일 수 있음"
            )
        elif explained := _bridging(right, left, restatements):
            verdict, cause = _unconfirmed(verdict), Cause.COVERAGE
            reason = (
                f"차이가 다음 기간의 {_names(report, explained)} 금액과 같음. "
                f"{link.right.statement}에만 소급 적용한 것일 수 있음"
            )
    return Finding(
        rule_id=rule.id,
        rule_version=rule.version,
        verdict=verdict,
        statement=_statement(link, scope),
        scope=scope,
        period=period,
        total_concept=link.left.component or link.left.concept,
        total_label=link.name,
        reason=reason,
        recalculation=Recalculation(
            reported=left.value,
            computed=right.value,
            difference=total((left.value, -right.value)),
            tolerance=total((left.interval.half_width, right.interval.half_width)),
            expression=f"{_right_name(link)} {right.value:,f}",
        ),
        evidence=tuple(_evidence(report, amount) for amount in (left, right, *explained)),
        cause=cause,
    )


def _right_period(link: Link, period: Period, body: _Facts) -> Period:
    if link.right_at is CompareAt.SAME:
        return period
    starts = {period.start} if period.start else _period_starts(link, period, body)
    if len(starts) != 1:
        # 분기 보고서는 3개월과 누적 기간이 함께 있을 수 있다. 추측하지 않는다.
        raise Unusable("기간의 시작일을 하나로 정할 수 없음")
    return Period(end=starts.pop() - timedelta(days=1))


def _period_starts(link: Link, period: Period, body: _Facts) -> set[date]:
    return {
        p.start
        for concept, p, _ in body
        if concept == link.period_from and p.end == period.end and p.start
    }


def _judge(rule: Rule, left: Amount, right: Amount) -> tuple[Verdict, str, Cause | None]:
    if left.interval.overlaps(right.interval):
        return Verdict.CONSISTENT, "두 금액이 허용 오차 안에서 같음", None
    verdict = MISMATCH_VERDICT[rule.tier]
    reason = "두 금액의 차이가 허용 오차를 넘음"
    if left.interval.overlaps(right.interval.scaled(Decimal(-1))):
        reason = "두 금액이 부호만 다름. XBRL 부호 표시의 문제일 수 있음"
        return _unconfirmed(verdict), reason, Cause.SIGN
    if rule.allowed_difference is not None:
        allowed = rule.allowed_difference
        reason = f"{reason}. {allowed.reason} ({allowed.source.clause})"
        return _unconfirmed(verdict), reason, Cause.COVERAGE
    return verdict, reason, Cause.AMOUNT


def _unconfirmed(verdict: Verdict) -> Verdict:
    """차이를 설명할 수 있으면 "오류"만 한 단계 낮춘다."""
    return Verdict.POSSIBLE if verdict is Verdict.ERROR else verdict


def _restatements(
    facts: _Facts, concepts: tuple[str, ...], closing: Period, unit: str
) -> list[Amount]:
    """기말 바로 다음 날 시작하는 기간에 실린 소급 조정액."""
    start = closing.end + timedelta(days=1)
    periods = {period for _, period, _ in facts if period.start == start}
    found = (_amounts(facts, concepts, period, unit) for period in sorted(periods, key=str))
    # 분기 보고서에는 3개월과 누적 기간이 함께 있을 수 있다. 같은 조정액을 두 번 더하지 않는다.
    return next((amounts for amounts in found if amounts), [])


def _amounts(facts: _Facts, concepts: tuple[str, ...], period: Period, unit: str) -> list[Amount]:
    """차이를 설명하는 데 쓸 수 있는 값. 0은 차이를 설명하지 못하고 허용 오차만 넓히므로 뺀다."""
    amounts: list[Amount] = []
    for concept in concepts:
        try:
            amount = amount_of(facts.get((concept, period, unit), ()))
        except Unusable:
            continue
        if amount is not None and amount.value:
            amounts.append(amount)
    return amounts


def _bridging(target: Amount, base: Amount, candidates: list[Amount]) -> tuple[Amount, ...]:
    """base에 더하면 target과 같아지는 가장 적은 수의 값. 없으면 빈 튜플."""
    for count in range(1, len(candidates) + 1):
        for chosen in combinations(candidates, count):
            bridged = sum_intervals(amount.interval for amount in (base, *chosen))
            if target.interval.overlaps(bridged):
                return chosen
    return ()


def _names(report: XbrlReport, amounts: tuple[Amount, ...]) -> str:
    return ", ".join(report.label(amount.fact.concept) for amount in amounts)


def _statement(link: Link, scope: Scope) -> str:
    return f"{link.left.statement} ↔ {_right_name(link)} - {scope}"


def _right_name(link: Link) -> str:
    prior = "" if link.right_at is CompareAt.SAME else "전기 "
    return f"{prior}{link.right.statement}"


def _evidence(report: XbrlReport, amount: Amount) -> Evidence:
    fact = amount.fact
    label = report.label(fact.concept)
    return Evidence(fact.concept, label, Decimal(1), amount.value, fact.location)


def _not_verifiable(
    rule: Rule,
    link: Link,
    scope: Scope,
    period: Period | None,
    reason: str,
    missing: tuple[str, ...] = (),
) -> Finding:
    return Finding(
        rule_id=rule.id,
        rule_version=rule.version,
        verdict=Verdict.NOT_VERIFIABLE,
        statement=_statement(link, scope),
        scope=scope,
        period=period,
        total_concept=link.left.component or link.left.concept,
        total_label=link.name,
        reason=reason,
        missing=missing,
    )
