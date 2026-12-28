"""정보보호 공시의 비율 검증: 공시된 투자액과 인력으로 비율을 다시 계산한다."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from worker.parsing.kisa import (
    INVESTMENT_RATIO,
    IT_INVESTMENT,
    IT_STAFF,
    SECURITY_INVESTMENT,
    SECURITY_STAFF,
    STAFF_RATIO,
    SecurityDisclosure,
)
from worker.parsing.model import Precision
from worker.verifier.finding import Cause, Evidence, Finding, Recalculation, Verdict
from worker.verifier.interval import Interval, total
from worker.verifier.rule import Check, Rule, Tier, ToleranceMethod


@dataclass(frozen=True, slots=True)
class _Columns:
    statement: str
    part: str
    whole: str
    ratio: str
    # 분자와 분모가 적힌 정밀도. 금액은 원 단위 그대로, 인원은 소수 첫째 자리까지 적힌다.
    precision: Precision


_COLUMNS = {
    Check.KISA_INVESTMENT_RATIO: _Columns(
        "투자현황", SECURITY_INVESTMENT, IT_INVESTMENT, INVESTMENT_RATIO, Precision(None)
    ),
    Check.KISA_STAFF_RATIO: _Columns(
        "인력현황", SECURITY_STAFF, IT_STAFF, STAFF_RATIO, Precision(1)
    ),
}


def verify_ratios(disclosures: Iterable[SecurityDisclosure], rule: Rule) -> tuple[Finding, ...]:
    """규칙의 유효기간에 드는 공시마다 판정 하나. check가 투자와 인력 중 무엇을 볼지 정한다."""
    columns = _COLUMNS[rule.check]
    return tuple(
        _verify(disclosure, rule, columns)
        for disclosure in disclosures
        # 공시 기한은 매년 6월 30일이다. 공시연도만 있고 공시일은 파일에 없다.
        if rule.is_valid_on(date(disclosure.year, 6, 30))
    )


def _verify(disclosure: SecurityDisclosure, rule: Rule, columns: _Columns) -> Finding:
    part, whole, ratio = (
        disclosure.values[name] for name in (columns.part, columns.whole, columns.ratio)
    )
    if part is None or whole is None or ratio is None:
        named = ((columns.part, part), (columns.whole, whole), (columns.ratio, ratio))
        missing = tuple(name for name, value in named if value is None)
        return _finding(disclosure, rule, columns, Verdict.NOT_VERIFIABLE, "빈칸이 있음", missing)
    if whole <= 0:
        return _finding(
            disclosure, rule, columns, Verdict.NOT_VERIFIABLE, "분모가 0이라 비율을 계산할 수 없음"
        )

    unit = _unit(ratio, rule.tolerance.method)
    interval = Interval.of(part, columns.precision)
    divisor = Interval.of(whole, columns.precision)
    verdict, reason = Verdict.CONSISTENT, "비율이 허용 오차 안에서 맞음"
    cause = None
    if not _within(ratio, unit, interval, divisor):
        # 이 규칙에는 "오류"를 확정할 A·B등급 근거가 없다.
        verdict = Verdict.POSSIBLE if rule.tier is Tier.C else Verdict.REVIEW
        reason, cause = "비율이 허용 오차를 넘어 맞지 않음", Cause.AMOUNT
        if _is_whole(ratio) and _within(ratio, Decimal(1), interval, divisor):
            reason = "소수점 첫째 자리 없이 정수로 적은 비율로 보임"
            cause = Cause.COVERAGE
    computed = (part / whole * 100).quantize(Decimal("0.0001"))
    return Finding(
        rule_id=rule.id,
        rule_version=rule.version,
        verdict=verdict,
        statement=_statement(disclosure, columns),
        scope=None,
        period=None,
        total_concept=columns.ratio,
        total_label=columns.ratio,
        reason=reason,
        recalculation=Recalculation(
            reported=ratio,
            computed=computed,
            difference=total((ratio, -computed)),
            tolerance=unit,
            expression=f"{part:,f} ÷ {whole:,f} × 100 = {computed:,f}",
        ),
        evidence=tuple(
            Evidence(name, name, Decimal(1), value, disclosure.location)
            for name, value in (
                (columns.ratio, ratio),
                (columns.part, part),
                (columns.whole, whole),
            )
        ),
        cause=cause,
    )


def _unit(ratio: Decimal, method: ToleranceMethod) -> Decimal:
    """비율 마지막 자리의 1단위. 반올림, 절사, 두 번 반올림한 값이 모두 이 안에 든다."""
    if method is ToleranceMethod.LAST_DIGIT and _is_whole(ratio):
        # 10.0으로 적었는지 정수 10으로 적었는지 파일에서 구분되지 않는다.
        return Decimal(1)
    return Decimal("0.1")


def _is_whole(ratio: Decimal) -> bool:
    return ratio == ratio.to_integral_value()


def _within(ratio: Decimal, unit: Decimal, part: Interval, whole: Interval) -> bool:
    """분자·분모의 구간에서 나올 수 있는 비율이 ratio ± unit과 겹치는지 나눗셈 없이 본다."""
    return (
        part.low * 100 <= (ratio + unit) * whole.high
        and part.high * 100 >= (ratio - unit) * whole.low
    )


def _statement(disclosure: SecurityDisclosure, columns: _Columns) -> str:
    return f"{disclosure.year}년 정보보호 공시 {columns.statement}"


def _finding(
    disclosure: SecurityDisclosure,
    rule: Rule,
    columns: _Columns,
    verdict: Verdict,
    reason: str,
    missing: tuple[str, ...] = (),
) -> Finding:
    return Finding(
        rule_id=rule.id,
        rule_version=rule.version,
        verdict=verdict,
        statement=_statement(disclosure, columns),
        scope=None,
        period=None,
        total_concept=columns.ratio,
        total_label=columns.ratio,
        reason=reason,
        missing=missing,
    )
