"""합계 표에 오류를 하나 심는다. 표에 보이는 근거로 원인을 가릴 수 있는 경우만 쓴다."""

import random
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Final, Literal

from training.problem import Cause, Problem
from worker.verifier.error_cause import (
    THOUSAND,
    UNPLACED,
    can_swap,
    explanations,
    flip,
    swap,
    swaps,
    with_value,
)
from worker.verifier.table import row_id
from worker.verifier.two_errors import candidates, is_fine

# 한 원인에서 살펴볼 후보 수. 설명이 겹치는 표는 더 시도해도 대개 겹친다.
_MAX_TRIES = 12
# 표의 값으로 행을 짚는 원인.
LISTED = tuple(cause for cause in Cause if cause not in UNPLACED and cause is not Cause.NONE)
# 원인이 아니라 문제 종류. 한 표에 오류를 둘 심는다.
TWO_ERRORS: Final = "오류 둘"
type Kind = Cause | Literal["오류 둘"]


def is_decidable(problem: Problem) -> bool:
    """정답이 하나뿐인 설명이거나, 흔적이 있는 유일한 설명이다.

    우연히 합계가 맞는 다른 설명이 남아 있어도 흔적으로 가릴 수 있으면 쓴다.
    """
    rows = frozenset(problem.row_ids.index(row) for row in problem.rows)
    best = candidates(problem)
    if problem.cause in UNPLACED:
        changed = problem.row_ids.index(problem.changed or "")
        if problem.cause is Cause.AMBIGUOUS:
            # 바꾼 행의 설명이 남은 후보 사이에 있어 표만으로 가릴 수 없다.
            return len(best) > 1 and any(changed in e.rows for e in best)
        # 코드가 우연히 맞는 설명 하나를 찾았지만 바꾼 행은 어느 설명에도 없다. 서비스는 설명이
        # 하나도 없으면 모델에 묻지 않고, 둘 이상이면 후보 여럿과 겹치므로 쓰지 않는다.
        found = explanations(problem)
        return len(best) == 1 and all(changed not in e.rows for e in found)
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
    options: list[tuple[int, Problem]] = []
    for tables in by_row.values():
        rng.shuffle(tables)
        options += enumerate(tables)
    rng.shuffle(options)
    # 자릿수가 많은 행이 더 자주 뽑히지 않게 행마다 한 번씩 돌아가며 본다.
    options.sort(key=lambda option: option[0])
    for _, broken in options[:_MAX_TRIES]:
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


def inject_two(problem: Problem, rng: random.Random) -> Problem | None:
    """다른 두 행에 오류를 심고, 코드가 그중 하나만 하나로 설명하는 표를 쓴다.

    제출 전 초안에는 한 표에 실수가 여럿일 수 있다. 정답은 설명되는 행이고 나머지 차이는 남는다.
    백만 원 단위 표는 우연히 맞는 조합이 많아 서비스가 두 원인 확인을 쓰지 않으므로 만들지 않는다.
    """
    if not is_fine(problem):
        return None
    for _ in range(_MAX_TRIES):
        first_cause, second_cause = rng.sample(LISTED, 2)
        firsts = [broken for _, broken in _candidates(problem, first_cause, rng)]
        if not firsts:
            continue
        first = rng.choice(firsts)
        seconds = [
            broken
            for _, broken in _candidates(first, second_cause, rng)
            if not {broken.changed, *broken.rows} & {first.changed, *first.rows}
        ]
        if not seconds:
            continue
        both = rng.choice(seconds)
        for one, other in ((first, both), (both, first)):
            marked = both.model_copy(
                update={
                    "cause": one.cause,
                    "row": one.row,
                    "partner": one.partner,
                    "changed": one.changed,
                    "second": other.changed,
                    "original": one.original,
                }
            )
            if marked.has_error() and is_decidable(marked):
                return marked
    return None


def _candidates(
    problem: Problem, cause: Cause, rng: random.Random
) -> Iterator[tuple[int, Problem]]:
    if cause is Cause.AMBIGUOUS:
        for listed in LISTED:
            for index, broken in _candidates(problem, listed, rng):
                yield (
                    index,
                    broken.model_copy(update={"cause": cause, "row": None, "partner": None}),
                )
        return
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
