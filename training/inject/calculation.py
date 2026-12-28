"""합계 표에 오류를 하나 심는다. 표에 보이는 근거로 원인을 가릴 수 있는 경우만 쓴다."""

import random
from collections.abc import Callable, Iterator
from decimal import Decimal

from training.problem import Cause, Problem
from worker.verifier.error_cause import (
    THOUSAND,
    can_swap,
    explanations,
    flip,
    swap,
    swaps,
    with_value,
)
from worker.verifier.table import row_id

# 한 원인에서 살펴볼 후보 수. 설명이 겹치는 표는 더 시도해도 대개 겹친다.
_MAX_TRIES = 12


def is_decidable(problem: Problem) -> bool:
    """정답이 하나뿐인 설명이거나, 흔적이 있는 유일한 설명이다.

    우연히 합계가 맞는 다른 설명이 남아 있어도 흔적으로 가릴 수 있으면 쓴다.
    """
    rows = frozenset(problem.row_ids.index(row) for row in problem.rows)
    found = explanations(problem)
    if problem.cause is Cause.UNLISTED:
        # 코드가 우연히 맞는 설명을 찾았지만 바꾼 행은 어느 설명에도 없다. 서비스는 설명이
        # 하나도 없으면 모델에 묻지 않으므로 그런 표는 쓰지 않는다.
        changed = problem.row_ids.index(problem.changed or "")
        return bool(found) and all(changed not in e.rows for e in found)
    traced = [e for e in found if e.traced]
    best = traced or found
    return len(best) == 1 and best[0].cause is problem.cause and best[0].rows == rows


def inject(
    problem: Problem,
    cause: Cause,
    rng: random.Random,
    accept: Callable[[Problem], bool] = is_decidable,
) -> Problem | None:
    """잘못 적을 행과 값을 무작위로 고른다. 큰 금액에만 심으면 모델이 그 습관을 배운다."""
    by_row: dict[int, list[Problem]] = {}
    for index, broken in _candidates(problem, cause, rng):
        by_row.setdefault(index, []).append(broken)
    candidates: list[tuple[int, Problem]] = []
    for tables in by_row.values():
        rng.shuffle(tables)
        candidates += enumerate(tables)
    rng.shuffle(candidates)
    # 자릿수가 많은 행이 더 자주 뽑히지 않게 행마다 한 번씩 돌아가며 본다.
    candidates.sort(key=lambda candidate: candidate[0])
    for _, broken in candidates[:_MAX_TRIES]:
        if broken.has_error() and accept(broken):
            return broken
    return None


def round_total(problem: Problem) -> Problem | None:
    """합계를 표시 단위 하나만큼 올린다. 허용 오차를 벗어나면 쓰지 않는다."""
    total = problem.lines[0]
    if total.decimals is None:
        return None
    rounded = with_value(problem, 0, total.shown + Decimal(1).scaleb(-total.decimals))
    return None if rounded.has_error() else rounded


def _candidates(
    problem: Problem, cause: Cause, rng: random.Random
) -> Iterator[tuple[int, Problem]]:
    for index, line in enumerate(problem.lines):
        for value in _wrong_values(problem, index, cause, rng):
            if value == value.to_integral_value() and value != line.shown:
                broken = with_value(problem, index, value)
                yield index, _marked(broken, cause, index, original=line.shown)
        if cause is Cause.SUBTOTAL and index > 0 and line.shown != 0:
            # 이 항목을 더하기 전의 합계를 적었다. 정답은 항목 행이고 합계 행도 받는다.
            total = problem.lines[0].shown - line.weight * line.shown
            broken = with_value(problem, 0, total)
            yield index, _marked(broken, cause, index, original=problem.lines[0].shown, partner=0)
        if cause is Cause.FORMULA and index > 0 and line.shown != 0:
            yield index, _marked(flip(problem, index), cause, index)
        if cause is Cause.LABEL:
            for other in range(index + 1, len(problem.lines)):
                if can_swap(problem, index, other):
                    swapped = swap(problem, index, other)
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
            "row": None if cause is Cause.UNLISTED else row_id(index),
            "changed": row_id(0 if cause is Cause.SUBTOTAL else index),
            "partner": None if partner is None else row_id(partner),
            "original": original,
        }
    )


def _wrong_values(
    problem: Problem, index: int, cause: Cause, rng: random.Random
) -> Iterator[Decimal]:
    line = problem.lines[index]
    if line.shown == 0:
        return
    match cause:
        case Cause.MISSING if index > 0:
            yield Decimal(0)
        case Cause.MOVED if index > 0:
            others = {o.shown for o in problem.lines[1:]} - {Decimal(0), line.shown}
            yield from sorted(others)
        case Cause.UNLISTED:
            # 목록의 어느 모양도 아닌 금액. 원래 값의 50~150%에서 고른다.
            yield (line.shown * Decimal(rng.randint(50, 150)) / 100).to_integral_value()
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
            yield from sorted(swaps(line.shown))
