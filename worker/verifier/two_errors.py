"""표의 원인 하나를 어디까지 믿을 수 있는지. 한 표에 오류가 둘인 경우와 합계를 안 고친 경우를 본다.

제출 전 초안에서는 한 표에 실수가 여럿이거나, 세부 항목만 고치고 합계를 그대로 두기도 한다.
"""

from bisect import bisect_left, bisect_right
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal

from worker.verifier.error_cause import (
    THOUSAND,
    ErrorCause,
    Explanation,
    can_swap,
    explanations,
    flip,
    is_possible,
    swaps,
)
from worker.verifier.table import SumTable, row_id

STALE_TOTAL = "세부 항목만 고치고 합계를 그대로 뒀을 수도 있음"
# 옳은 금액이 표에서 정해져 합계가 맞는지 계산할 수 있는 원인. 나머지는 옳은 금액을 몰라 어떤
# 차이에도 들어맞는다.
_CORRECTABLE = frozenset(
    {
        ErrorCause.UNIT,
        ErrorCause.TRANSPOSED,
        ErrorCause.SIGN,
        ErrorCause.FORMULA,
        ErrorCause.LABEL,
        ErrorCause.SUBTOTAL,
    }
)
# 백만 원 단위로 적은 표는 허용 오차가 커서 우연히 맞는 조합이 많다(docs/harness.md).
_COARSEST = -3


@dataclass(frozen=True, slots=True)
class _Correction:
    explanation: Explanation
    # 고쳤을 때 "합계 - 다시 더한 합"이 바뀌는 양.
    change: Decimal


def rules_out_a_stale_total(table: SumTable, cause: ErrorCause) -> bool:
    """표와 맞는 원인이 합계를 그대로 뒀을 가능성을 물리칠 만한 근거인지."""
    return cause in _CORRECTABLE and is_fine(table)


def candidates(table: SumTable) -> list[Explanation]:
    """표만으로 고를 수 있는 설명.

    고쳐서 합계가 맞는지 계산되는 설명을 먼저 믿는다. 흔적(전기·다른 재무제표와 같음)은 우연히
    같은 금액일 때도 생기기 때문이다. 그 안에서는 흔적이 있는 설명을 고른다. 부호 오류와 잘못된
    계산식은 당기만 보면 같고 전기 합계로만 가려진다.
    """
    found = explanations(table)
    pool = [e for e in found if rules_out_a_stale_total(table, e.cause)] or found
    return [e for e in pool if e.traced] or pool


def is_supported(table: SumTable, cause: ErrorCause, row: str) -> bool:
    """그 행이 그 원인으로 틀렸다고 볼 수 있는지. 다른 행의 오류와 함께 고쳐야 맞는 것도 받는다."""
    return is_possible(table, cause, row) or bool(partners(table, cause, row))


def has_partners(table: SumTable) -> bool:
    return any(_pairs(table))


def partners(table: SumTable, cause: ErrorCause, row: str) -> list[Explanation]:
    """그 행의 그 원인과 함께 고치면 합계가 맞는, 다른 행의 오류들."""
    found = []
    for pair in _pairs(table):
        for one, other in (pair, pair[::-1]):
            if one.cause is cause and row in {row_id(index) for index in one.rows}:
                found.append(other)
    return found


def is_fine(table: SumTable) -> bool:
    """원·천 원 단위 표. 백만 원 단위 표는 두 원인을 함께 고치는 확인을 쓰지 않는다."""
    return all(line.decimals is None or line.decimals >= _COARSEST for line in table.lines)


def _pairs(table: SumTable) -> Iterator[tuple[Explanation, Explanation]]:
    if not is_fine(table) or len({line.concept for line in table.lines}) < len(table.lines):
        return
    result = table.recalculation()
    # 고쳐도 합계가 거의 그대로인 것은 다른 오류와 묶어도 뜻이 없다.
    found = (c for c in _corrections(table) if abs(c.change) > result.tolerance)
    corrections = sorted(found, key=lambda c: c.change)
    changes = [c.change for c in corrections]
    for position, one in enumerate(corrections):
        needed = -result.difference - one.change
        start = bisect_left(changes, needed - result.tolerance)
        end = bisect_right(changes, needed + result.tolerance)
        for other in corrections[max(start, position + 1) : end]:
            if not one.explanation.rows & other.explanation.rows:
                yield one.explanation, other.explanation


def _corrections(table: SumTable) -> Iterator[_Correction]:
    def correct(cause: ErrorCause, change: Decimal, *rows: int) -> _Correction:
        return _Correction(Explanation(cause, frozenset(rows), traced=False), change)

    previous = table.previous()
    formula_holds = previous is not None and not previous.has_error()
    # 금액 1이 늘 때 "합계 - 다시 더한 합"이 바뀌는 양.
    effects = [Decimal(1), *(-line.weight for line in table.lines[1:])]
    for index, (line, effect) in enumerate(zip(table.lines, effects, strict=True)):
        for value in (line.shown * THOUSAND, line.shown / THOUSAND):
            if value != value.to_integral_value():
                continue
            yield correct(ErrorCause.UNIT, effect * (value - line.shown), index)
        for value in swaps(line.shown):
            yield correct(ErrorCause.TRANSPOSED, effect * (value - line.shown), index)
        yield correct(ErrorCause.SIGN, -2 * effect * line.shown, index)
        if index > 0:
            yield correct(ErrorCause.SUBTOTAL, -effect * line.shown, 0, index)
            before = flip(table, index).previous()
            if not formula_holds and (before is None or not before.has_error()):
                yield correct(ErrorCause.FORMULA, -2 * effect * line.shown, index)
        for other in range(index + 1, len(table.lines)):
            if can_swap(table, index, other):
                moved = table.lines[other].shown - line.shown
                yield correct(ErrorCause.LABEL, (effect - effects[other]) * moved, index, other)
