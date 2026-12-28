"""합계 표에 오류를 하나 심는다. 표만 보고 세울 수 있는 설명이 하나뿐인 경우만 쓴다."""

import random
from collections.abc import Iterator
from decimal import Decimal

from training.problem import Cause, Line, Problem, row_id
from worker.verifier.finding import Verdict

THOUSAND = Decimal(1000)
# 한 원인에서 살펴볼 후보 수. 설명이 겹치는 표는 더 시도해도 대개 겹친다.
_MAX_TRIES = 12


def inject(problem: Problem, cause: Cause, rng: random.Random) -> Problem | None:
    """잘못 적을 행과 값을 무작위로 고른다. 큰 금액에만 심으면 모델이 그 습관을 배운다."""
    candidates: list[tuple[int, int, Decimal]] = []
    for index, line in enumerate(problem.lines):
        values = [
            value
            for value in _wrong_values(line, cause)
            if value == value.to_integral_value() and value not in (0, line.shown)
        ]
        rng.shuffle(values)
        candidates += [(nth, index, value) for nth, value in enumerate(values)]
    rng.shuffle(candidates)
    # 자릿수가 많은 행이 더 자주 뽑히지 않게 행마다 한 번씩 돌아가며 본다.
    candidates.sort(key=lambda candidate: candidate[0])
    for _, index, value in candidates[:_MAX_TRIES]:
        broken = _with_value(problem, index, value).model_copy(
            update={
                "cause": cause,
                "row": row_id(index),
                "original": problem.lines[index].shown,
            }
        )
        if broken.has_error() and explanations(broken) == {(cause, index)}:
            return broken
    return None


def round_total(problem: Problem) -> Problem | None:
    """합계를 표시 단위 하나만큼 올린다. 허용 오차를 벗어나면 쓰지 않는다."""
    total = problem.lines[0]
    if total.decimals is None:
        return None
    rounded = _with_value(problem, 0, total.shown + Decimal(1).scaleb(-total.decimals))
    return None if rounded.has_error() else rounded


def explanations(problem: Problem) -> set[tuple[Cause, int]]:
    """표만 보고 세울 수 있는 설명을 모두 찾는다."""

    def fixes(index: int, value: Decimal) -> bool:
        return _with_value(problem, index, value).finding().verdict is Verdict.CONSISTENT

    found: set[tuple[Cause, int]] = set()
    for index, line in enumerate(problem.lines):
        if line.shown == 0:
            continue
        if any(fixes(index, value) for value in (line.shown * THOUSAND, line.shown / THOUSAND)):
            found.add((Cause.UNIT, index))
        if any(fixes(index, value) for value in _swaps(line.shown)):
            found.add((Cause.TRANSPOSED, index))
        if fixes(index, -line.shown):
            found.add((Cause.SIGN, index))
        if line.shown == line.prior:
            found.add((Cause.PRIOR, index))
        if line.shown == line.other_scope:
            found.add((Cause.SCOPE, index))
    return found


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


def _with_value(problem: Problem, index: int, value: Decimal) -> Problem:
    lines = list(problem.lines)
    lines[index] = lines[index].model_copy(update={"shown": value})
    return problem.model_copy(update={"lines": tuple(lines)})
