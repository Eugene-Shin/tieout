"""합계 표에 오류를 하나 심는다. 표에 보이는 근거로 원인을 가릴 수 있는 경우만 쓴다."""

import random
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal

from training.problem import Cause, Line, Problem, row_id

THOUSAND = Decimal(1000)
# 한 원인에서 살펴볼 후보 수. 설명이 겹치는 표는 더 시도해도 대개 겹친다.
_MAX_TRIES = 12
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


@dataclass(frozen=True, slots=True)
class Explanation:
    cause: Cause
    rows: frozenset[int]
    # 합계가 맞아떨어지는 것 말고도 전기나 다른 재무제표에 흔적이 있다.
    traced: bool


def inject(problem: Problem, cause: Cause, rng: random.Random) -> Problem | None:
    """잘못 적을 행과 값을 무작위로 고른다. 큰 금액에만 심으면 모델이 그 습관을 배운다."""
    by_row: dict[int, list[Problem]] = {}
    for index, broken in _candidates(problem, cause):
        by_row.setdefault(index, []).append(broken)
    candidates: list[tuple[int, Problem]] = []
    for tables in by_row.values():
        rng.shuffle(tables)
        candidates += enumerate(tables)
    rng.shuffle(candidates)
    # 자릿수가 많은 행이 더 자주 뽑히지 않게 행마다 한 번씩 돌아가며 본다.
    candidates.sort(key=lambda candidate: candidate[0])
    for _, broken in candidates[:_MAX_TRIES]:
        if broken.has_error() and is_decidable(broken):
            return broken
    return None


def round_total(problem: Problem) -> Problem | None:
    """합계를 표시 단위 하나만큼 올린다. 허용 오차를 벗어나면 쓰지 않는다."""
    total = problem.lines[0]
    if total.decimals is None:
        return None
    rounded = _with_value(problem, 0, total.shown + Decimal(1).scaleb(-total.decimals))
    return None if rounded.has_error() else rounded


def is_decidable(problem: Problem) -> bool:
    """정답이 하나뿐인 설명이거나, 흔적이 있는 유일한 설명이다.

    우연히 합계가 맞는 다른 설명이 남아 있어도 흔적으로 가릴 수 있으면 쓴다.
    """
    rows = frozenset(problem.row_ids.index(row) for row in problem.rows)
    found = explanations(problem)
    traced = [e for e in found if e.traced]
    best = traced or found
    return len(best) == 1 and best[0].cause is problem.cause and best[0].rows == rows


def explanations(problem: Problem) -> list[Explanation]:
    """표만 보고 세울 수 있는 설명을 모두 찾는다."""
    previous = problem.previous()
    # 전기가 같은 계산식으로 맞으면 계산식은 틀리지 않았다.
    formula_holds = previous is not None and not previous.has_error()

    def balances(changed: Problem) -> bool:
        return not changed.has_error()

    found: list[Explanation] = []

    def add(cause: Cause, *rows: int, traced: bool) -> None:
        found.append(Explanation(cause, frozenset(rows), traced))

    for index, line in enumerate(problem.lines):
        if line.shown == 0:
            continue
        for value in (line.shown * THOUSAND, line.shown / THOUSAND):
            if balances(_with_value(problem, index, value)):
                near = _similar(value, line.prior) and not _similar(line.shown, line.prior)
                add(Cause.UNIT, index, traced=near)
        if any(balances(_with_value(problem, index, value)) for value in _swaps(line.shown)):
            add(Cause.TRANSPOSED, index, traced=False)
        if balances(_with_value(problem, index, -line.shown)):
            opposite = line.prior is not None and line.prior * line.shown < 0
            add(Cause.SIGN, index, traced=opposite and formula_holds)
        if index > 0 and not formula_holds:
            flipped = _flip(problem, index)
            before = flipped.previous()
            if balances(flipped) and (before is None or balances(before)):
                add(Cause.FORMULA, index, traced=before is not None)
        if line.concept not in _STEADY:
            if line.shown == line.prior:
                add(Cause.PRIOR, index, traced=True)
            if line.shown == line.other_scope:
                add(Cause.SCOPE, index, traced=True)
        for other in range(index + 1, len(problem.lines)):
            if not _can_swap(problem, index, other):
                continue
            swapped = _swap(problem, index, other)
            if balances(swapped):
                near = _distance(swapped, index, other) < _distance(problem, index, other) / 2
                add(Cause.LABEL, index, other, traced=near)
    return found


def _candidates(problem: Problem, cause: Cause) -> Iterator[tuple[int, Problem]]:
    for index, line in enumerate(problem.lines):
        for value in _wrong_values(line, cause):
            if value == value.to_integral_value() and value not in (0, line.shown):
                broken = _with_value(problem, index, value)
                yield index, _marked(broken, cause, index, original=line.shown)
        if cause is Cause.FORMULA and index > 0 and line.shown != 0:
            yield index, _marked(_flip(problem, index), cause, index)
        if cause is Cause.LABEL:
            for other in range(index + 1, len(problem.lines)):
                if _can_swap(problem, index, other):
                    swapped = _swap(problem, index, other)
                    yield index, _marked(swapped, cause, index, partner=other)


def _marked(
    problem: Problem,
    cause: Cause,
    index: int,
    *,
    original: Decimal | None = None,
    partner: int | None = None,
) -> Problem:
    return problem.model_copy(
        update={
            "cause": cause,
            "row": row_id(index),
            "partner": None if partner is None else row_id(partner),
            "original": original,
        }
    )


def _wrong_values(line: Line, cause: Cause) -> Iterator[Decimal]:
    match cause:
        case Cause.UNIT:
            yield line.shown / THOUSAND
            yield line.shown * THOUSAND
        case Cause.PRIOR if line.prior is not None:
            yield line.prior
        case Cause.SCOPE if line.other_scope is not None:
            yield line.other_scope
        case Cause.SIGN:
            yield -line.shown
        case Cause.TRANSPOSED:
            yield from sorted(_swaps(line.shown))


def _swaps(value: Decimal) -> set[Decimal]:
    """이웃한 두 자리를 바꾼 값. 첫 자리가 0이 되는 경우는 뺀다."""
    sign, digits = (-1 if value < 0 else 1), f"{abs(value):f}".split(".")[0]
    results = set()
    for i in range(len(digits) - 1):
        swapped = digits[:i] + digits[i + 1] + digits[i] + digits[i + 2 :]
        if swapped != digits and swapped[0] != "0":
            results.add(sign * Decimal(swapped))
    return results


def _can_swap(problem: Problem, first: int, second: int) -> bool:
    """함께 더하는 두 항목은 바꿔도 합계가 같아 규칙으로 드러나지 않는다."""
    a, b = problem.lines[first], problem.lines[second]
    return (
        0 not in (a.shown, b.shown) and a.shown != b.shown and (first == 0 or a.weight != b.weight)
    )


def _swap(problem: Problem, first: int, second: int) -> Problem:
    a, b = problem.lines[first].shown, problem.lines[second].shown
    return _with_value(_with_value(problem, first, b), second, a)


def _flip(problem: Problem, index: int) -> Problem:
    return _with_line(problem, index, weight=-problem.lines[index].weight)


def _similar(value: Decimal, prior: Decimal | None) -> bool:
    return prior is not None and prior != 0 and Decimal("0.1") < abs(value / prior) < 10


def _distance(problem: Problem, *rows: int) -> float:
    """당기가 전기에서 몇 배나 벗어났는지. 전기가 없으면 가릴 수 없다."""
    total = 0.0
    for line in (problem.lines[row] for row in rows):
        if not line.prior:
            return 0.0
        total += abs(float((line.shown / line.prior).copy_abs().log10()))
    return total


def _with_value(problem: Problem, index: int, value: Decimal) -> Problem:
    return _with_line(problem, index, shown=value)


def _with_line(problem: Problem, index: int, **changed: Decimal) -> Problem:
    lines = list(problem.lines)
    lines[index] = lines[index].model_copy(update=changed)
    return problem.model_copy(update={"lines": tuple(lines)})
