"""반올림된 숫자가 실제로 가질 수 있는 값의 구간.

XBRL Calculations 1.1의 round-to-nearest 방식이다. 10의 -d승 단위로 보고된 값 v의 참값은
[v - 0.5·10^-d, v + 0.5·10^-d] 안에 있다. 항목마다 구간을 더하므로 허용 오차가
공시 단위와 합산 항목 수에 따라 자동으로 정해진다.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Context, Decimal, localcontext

from worker.parsing.model import Precision

# 원 단위 수백조 금액도 반올림 없이 더할 자릿수.
_EXACT = Context(prec=60)
_HALF = Decimal("0.5")


@dataclass(frozen=True, slots=True)
class Interval:
    low: Decimal
    high: Decimal

    @classmethod
    def of(cls, value: Decimal, precision: Precision) -> "Interval":
        if precision.digits is None:
            return cls(value, value)
        with localcontext(_EXACT):
            half_unit = _HALF.scaleb(-precision.digits)
            return cls(value - half_unit, value + half_unit)

    def scaled(self, weight: Decimal) -> "Interval":
        with localcontext(_EXACT):
            ends = (self.low * weight, self.high * weight)
        return Interval(min(ends), max(ends))

    def overlaps(self, other: "Interval") -> bool:
        """끝점만 닿아도 겹친 것으로 본다."""
        return self.low <= other.high and other.low <= self.high

    def intersection(self, other: "Interval") -> "Interval | None":
        if not self.overlaps(other):
            return None
        return Interval(max(self.low, other.low), min(self.high, other.high))

    @property
    def half_width(self) -> Decimal:
        with localcontext(_EXACT):
            return (self.high - self.low) * _HALF


def total(values: Iterable[Decimal]) -> Decimal:
    with localcontext(_EXACT):
        return sum(values, Decimal(0))


def sum_intervals(intervals: Iterable[Interval]) -> Interval:
    items = list(intervals)
    return Interval(total(i.low for i in items), total(i.high for i in items))
