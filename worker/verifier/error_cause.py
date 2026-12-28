"""합계 표의 숫자가 왜 틀렸는지에 대한 설명을 표의 값만으로 따진다.

모델이 고른 원인을 그대로 믿지 않고, 그 원인이면 합계가 맞아떨어지는지 코드로 확인한다.
학습 문제를 만들 때도 같은 코드로 정답이 하나뿐인지 본다.
"""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from worker.verifier.table import SumTable, row_id

THOUSAND = Decimal(1000)
# 고친 값이 전기 금액에 이만큼(log10 거리) 넘게 가까워지면 흔적으로 본다.
_CLOSER = 0.3
# 전기나 다른 재무제표와 같은 금액인 것이 보통인 항목. 같다는 이유로 의심하지 않는다.
_STEADY = frozenset(
    {
        "dart_CapitalSurplus",
        "dart_ElementsOfOtherStockholdersEquity",
        "dart_IssuedCapitalOfCommonStock",
        "dart_IssuedCapitalOfPreferredStock",
        "dart_OtherCapitalAdjustments",
        "dart_OtherCapitalSurplus",
        "ifrs-full_IssuedCapital",
        "ifrs-full_SharePremium",
        "ifrs-full_TreasuryShares",
    }
)


class ErrorCause(StrEnum):
    UNIT = "단위 착오"
    PRIOR = "전기 수치 복사"
    TRANSPOSED = "자릿수 전치"
    SIGN = "부호 오류"
    SCOPE = "연결·별도 혼용"
    FORMULA = "잘못된 계산식"
    LABEL = "항목 이름을 잘못 붙임"
    MISSING = "금액 빠뜨림"
    MOVED = "다른 항목 금액을 옮겨 적음"
    SUBTOTAL = "소계 갱신 누락"
    # 표의 값으로는 목록의 어느 원인으로도 설명할 수 없다. 코드가 확인할 행이 없다.
    UNLISTED = "목록에 없음"
    # 표의 값으로 성립하는 설명이 둘 이상이라 하나로 정할 수 없다.
    AMBIGUOUS = "후보 여럿"
    NONE = "오류 없음"


@dataclass(frozen=True, slots=True)
class Explanation:
    cause: ErrorCause
    rows: frozenset[int]
    # 합계가 맞아떨어지는 것 말고도 전기나 다른 재무제표에 흔적이 있다.
    traced: bool


def explanations(table: SumTable) -> list[Explanation]:
    """표만 보고 세울 수 있는 설명을 모두 찾는다."""
    previous = table.previous()
    # 전기가 같은 계산식으로 맞으면 계산식은 틀리지 않았다.
    formula_holds = previous is not None and not previous.has_error()

    def balances(changed: SumTable) -> bool:
        return not changed.has_error()

    found: list[Explanation] = []

    def add(cause: ErrorCause, *rows: int, traced: bool) -> None:
        found.append(Explanation(cause, frozenset(rows), traced))

    moved: dict[int, float] = {}
    for index, line in enumerate(table.lines):
        needed = _needed(table, index)
        fills = needed is not None and balances(with_value(table, index, needed))
        if line.shown == 0:
            if index > 0 and fills and needed:
                add(ErrorCause.MISSING, index, traced=_similar(needed, line.prior))
            continue
        repeated = any(o.shown == line.shown for o in table.lines[1:] if o is not line)
        if index > 0 and fills and needed is not None and repeated:
            # 같은 금액인 두 행 중 어느 쪽을 고쳐도 합계가 맞아, 전기에 가까워지는 쪽을 본다.
            moved[index] = _distance_to(line.shown, line.prior) - _distance_to(needed, line.prior)
        # 합계를 고치지 않은 채 이 항목이 더해졌다.
        if index > 0 and balances(with_value(table, index, Decimal(0))):
            # 합계가 나머지 항목의 합과 원 단위까지 같으면 우연으로 보기 어렵다.
            exact = table.lines[0].shown == _sum(table) - line.weight * line.shown
            add(ErrorCause.SUBTOTAL, 0, index, traced=exact)
        for value in (line.shown * THOUSAND, line.shown / THOUSAND):
            if balances(with_value(table, index, value)):
                near = _similar(value, line.prior) and not _similar(line.shown, line.prior)
                add(ErrorCause.UNIT, index, traced=near)
        if any(balances(with_value(table, index, value)) for value in swaps(line.shown)):
            add(ErrorCause.TRANSPOSED, index, traced=False)
        if balances(with_value(table, index, -line.shown)):
            opposite = line.prior is not None and line.prior * line.shown < 0
            add(ErrorCause.SIGN, index, traced=opposite and formula_holds)
        if index > 0 and not formula_holds:
            flipped = flip(table, index)
            before = flipped.previous()
            if balances(flipped) and (before is None or balances(before)):
                add(ErrorCause.FORMULA, index, traced=before is not None)
        if line.concept not in _STEADY:
            if line.shown == line.prior:
                add(ErrorCause.PRIOR, index, traced=True)
            if line.shown == line.other_scope:
                add(ErrorCause.SCOPE, index, traced=True)
        for other in range(index + 1, len(table.lines)):
            if not can_swap(table, index, other):
                continue
            swapped = swap(table, index, other)
            if balances(swapped):
                near = _distance(swapped, index, other) < _distance(table, index, other) / 2
                add(ErrorCause.LABEL, index, other, traced=near)
    for index, gain in moved.items():
        shown = table.lines[index].shown
        rivals = [g for i, g in moved.items() if i != index and table.lines[i].shown == shown]
        clear = gain > _CLOSER and gain > 3 * max([*rivals, 0.01])
        add(ErrorCause.MOVED, index, traced=clear)
    return found


def _needed(table: SumTable, index: int) -> Decimal | None:
    """그 행만 고쳐 합계를 맞출 때의 값. 정수가 아니면 한 행의 잘못으로 보지 않는다."""
    total = table.lines[0]
    computed = _sum(table)
    if index == 0:
        value = computed
    else:
        value = table.lines[index].shown + (total.shown - computed) / table.lines[index].weight
    if value != value.to_integral_value() or value == table.lines[index].shown:
        return None
    return value


def _sum(table: SumTable) -> Decimal:
    return sum((item.weight * item.shown for item in table.lines[1:]), Decimal(0))


def _distance_to(value: Decimal, prior: Decimal | None) -> float:
    if not prior or not value or (value < 0) != (prior < 0):
        return 9.0
    return abs(float((value / prior).copy_abs().log10()))


# 행을 짚지 않는 답. 코드가 확인할 행이 없다.
UNPLACED = frozenset({ErrorCause.UNLISTED, ErrorCause.AMBIGUOUS})


def candidates(table: SumTable) -> list[Explanation]:
    """표만으로 고를 수 있는 설명. 흔적이 있는 설명이 있으면 그것만 남긴다."""
    found = explanations(table)
    return [e for e in found if e.traced] or found


def is_possible(table: SumTable, cause: ErrorCause, row: str) -> bool:
    """그 행이 그 원인으로 틀렸다고 볼 수 있는지. 확정이 아니라 표와 모순되지 않는다는 뜻이다."""
    return any(
        found.cause is cause and row in {row_id(index) for index in found.rows}
        for found in explanations(table)
    )


def swaps(value: Decimal) -> set[Decimal]:
    """이웃한 두 자리를 바꾼 값. 첫 자리가 0이 되는 경우는 뺀다."""
    sign, digits = (-1 if value < 0 else 1), f"{abs(value):f}".split(".")[0]
    results = set()
    for i in range(len(digits) - 1):
        swapped = digits[:i] + digits[i + 1] + digits[i] + digits[i + 2 :]
        if swapped != digits and swapped[0] != "0":
            results.add(sign * Decimal(swapped))
    return results


def can_swap(table: SumTable, first: int, second: int) -> bool:
    """함께 더하는 두 항목은 바꿔도 합계가 같아 규칙으로 드러나지 않는다."""
    a, b = table.lines[first], table.lines[second]
    return (
        0 not in (a.shown, b.shown) and a.shown != b.shown and (first == 0 or a.weight != b.weight)
    )


def swap[T: SumTable](table: T, first: int, second: int) -> T:
    a, b = table.lines[first].shown, table.lines[second].shown
    return with_value(with_value(table, first, b), second, a)


def flip[T: SumTable](table: T, index: int) -> T:
    return _with_line(table, index, weight=-table.lines[index].weight)


def _similar(value: Decimal, prior: Decimal | None) -> bool:
    return prior is not None and prior != 0 and Decimal("0.1") < abs(value / prior) < 10


def _distance(table: SumTable, *rows: int) -> float:
    """당기가 전기에서 몇 배나 벗어났는지. 전기가 없으면 가릴 수 없다."""
    total = 0.0
    for line in (table.lines[row] for row in rows):
        if not line.prior:
            return 0.0
        total += abs(float((line.shown / line.prior).copy_abs().log10()))
    return total


def with_value[T: SumTable](table: T, index: int, value: Decimal) -> T:
    return _with_line(table, index, shown=value)


def _with_line[T: SumTable](table: T, index: int, **changed: Decimal) -> T:
    lines = list(table.lines)
    lines[index] = lines[index].model_copy(update=changed)
    return table.model_copy(update={"lines": tuple(lines)})
