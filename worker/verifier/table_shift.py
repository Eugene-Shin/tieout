"""재무제표 한 표의 금액이 통째로 감사보고서와 어긋났는지 본다.

줄 하나가 아니라 한 기간의 줄 대부분이 같은 방식으로 다를 때만 표 전체의 문제로 본다. 줄마다 보는
audited-statement-amount는 두 기간이 모두 다르면 담은 범위가 다른 것으로 보아 "검토 필요"로 낮춘다.
"""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal

from worker.parsing.audited import YEARS, AuditedStatements
from worker.parsing.statements import FilingStatements
from worker.verifier.audited_table import (
    Pair,
    Relation,
    Table,
    compare,
    compared_tables,
    whole,
)
from worker.verifier.finding import Cause, Finding, Verdict
from worker.verifier.interval import Interval
from worker.verifier.pairing import plain_name
from worker.verifier.rule import Rule

# 표 전체의 문제로 볼 줄의 수와 비율. 공식 기준이 아니라 이미 본 공시에서 정한 값이다.
_LINES = 3
_SHARE = Decimal("0.8")
# 천원이나 백만원 단위를 잘못 적으면 금액이 이만큼 달라진다.
_SCALES = tuple(Decimal(1).scaleb(power) for power in (3, 6, -3, -6))
# 작은 숫자는 단위가 달라도 우연히 맞을 수 있다.
_DIGITS = 4


@dataclass(frozen=True, slots=True)
class Shift:
    """한 기간의 표 전체가 같은 방식으로 다른 것."""

    year: int
    # 같은 방식으로 다른 줄. 본문에 나온 순서다.
    lines: Sequence[Pair]
    reason: str
    cause: Cause


def table_shifts(table: Table) -> tuple[Shift, ...]:
    return tuple(s for year in range(YEARS) if (s := _unit_shift(table, year)))


def shift_finding(table: Table, shift: Shift, verdict: Verdict) -> Finding:
    """첫 줄의 금액을 대표로 적고, 나머지 줄은 본문의 위치를 근거에 담는다."""
    first, *others = (
        compare(table, pair, pair.years[shift.year], verdict, shift.reason, shift.cause)
        for pair in shift.lines
    )
    evidence = (*first.evidence, *(other.evidence[0] for other in others))
    return replace(first, total_concept="", total_label="표 전체", evidence=evidence)


def verify_statement_units(
    rule: Rule, statements: FilingStatements | None, audited: AuditedStatements | None
) -> tuple[Finding, ...]:
    """재무제표에 적힌 금액 단위가 맞는지 기간마다 하나씩 판정한다."""
    findings: list[Finding] = []
    for table in compared_tables(rule, statements, audited):
        if isinstance(table, Finding):
            findings.append(table)
        else:
            findings.extend(_verify_units(table))
    return tuple(findings)


def _verify_units(table: Table) -> Iterator[Finding]:
    for year in range(YEARS):
        if shift := _unit_shift(table, year):
            yield shift_finding(table, shift, table.mismatch)
            continue
        same = [
            pair
            for pair in _comparable(table, year)
            if pair.years[year].relation in (Relation.SAME, Relation.OPPOSITE)
        ]
        yield _agreement(table, year, same, "감사보고서와 금액 단위가 같음")


def _agreement(table: Table, year: int, same: Sequence[Pair], reason: str) -> Finding:
    if len(same) < _LINES:
        reason = f"{'전기' if year else '당기'}에 감사보고서와 금액이 맞는 줄이 {_LINES}개보다 적음"
        return whole(table.rule, table.statement, table.scope, reason)
    found = compare(table, same[0], same[0].years[year], Verdict.CONSISTENT, reason, None)
    return replace(found, total_concept="", total_label="표 전체")


def _unit_shift(table: Table, year: int) -> Shift | None:
    pairs = _comparable(table, year)
    for scale in _SCALES:
        lines = [pair for pair in pairs if _is_scaled(pair, year, scale)]
        if _is_whole(lines, pairs):
            times = f"{scale:,f}배" if scale > 1 else f"{1 / scale:,f}분의 1"
            reason = (
                f"비교한 {len(pairs)}줄 중 {len(lines)}줄이 감사보고서 금액의 {times}임. "
                "표에 적힌 금액 단위가 잘못되었을 수 있음"
            )
            # 표 전체의 문제로 정해지면 이름이 조금 다르거나 숫자가 작은 줄도 함께 묶는다.
            every = [p for p in _shown(table, year) if _is_scaled(p, year, scale)]
            return Shift(year, every, reason, Cause.UNIT)
    return None


def _is_whole(lines: Sequence[Pair], compared: Sequence[Pair]) -> bool:
    return len(lines) >= _LINES and len(lines) >= _SHARE * len(compared)


def _shown(table: Table, year: int) -> list[Pair]:
    """두 문서에 모두 금액이 있는 줄. 주당이익은 표의 단위를 따르지 않는다."""
    return [
        pair
        for _, pair in sorted(table.pairs.items())
        if (found := pair.years.get(year))
        and found.printed.value
        and found.audited.value
        and "주당" not in pair.printed.label
    ]


def _comparable(table: Table, year: int) -> list[Pair]:
    """표 전체의 문제인지 가릴 줄. 다른 항목이 짝지어졌을 수 있는 줄은 뺀다."""
    return [
        pair
        for pair in _shown(table, year)
        if plain_name(pair.printed.label) == plain_name(pair.audited.label)
        and _digits(pair.years[year].audited.value or Decimal(0)) >= _DIGITS
    ]


def _digits(value: Decimal) -> int:
    return len(value.normalize().as_tuple().digits)


def _is_scaled(pair: Pair, year: int, scale: Decimal) -> bool:
    found = pair.years[year]
    mine = Interval.of(abs(found.printed.value or Decimal(0)), found.printed.precision)
    theirs = Interval.of(abs(found.audited.value or Decimal(0)), pair.audited.precision)
    return mine.overlaps(theirs.scaled(scale))
