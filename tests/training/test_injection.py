import random
from decimal import Decimal

import pytest

from tests.training.samples import MILLION, clean, line
from training.inject.calculation import explanations, inject, round_total
from training.problem import Cause
from worker.verifier.finding import Verdict

CAUSES = [cause for cause in Cause if cause is not Cause.NONE]


@pytest.mark.parametrize("cause", CAUSES)
def test_an_injected_error_has_exactly_one_explanation(cause: Cause) -> None:
    broken = inject(clean(), cause, random.Random(0))  # noqa: S311
    assert broken is not None
    assert broken.cause is cause
    assert broken.row is not None
    index = broken.row_ids.index(broken.row)
    assert broken.original == clean().lines[index].shown
    assert broken.lines[index].shown != broken.original
    assert broken.finding().verdict is not Verdict.CONSISTENT
    assert explanations(broken) == {(cause, index)}


def test_the_injected_row_is_not_always_the_same() -> None:
    rows = set()
    for seed in range(20):
        broken = inject(clean(), Cause.UNIT, random.Random(seed))  # noqa: S311
        assert broken is not None
        rows.add(broken.row)
    assert len(rows) > 1


def test_no_error_is_injected_when_another_explanation_remains() -> None:
    """전기와 같은 값이 이미 있으면 전기 수치 복사로도 읽힌다."""
    problem = clean()
    same = (line("현금", 862, 862, 640), line("재고", 415, 415, 318))
    lines = (problem.lines[0], *same, problem.lines[3])
    changed = problem.model_copy(update={"lines": lines})
    assert inject(changed, Cause.UNIT, random.Random(0)) is None  # noqa: S311


def test_a_rounding_difference_stays_normal() -> None:
    rounded = round_total(clean())
    assert rounded is not None
    assert rounded.lines[0].shown == Decimal(1205 * MILLION)
    assert not rounded.has_error()
    assert rounded.cause is Cause.NONE


def test_an_exact_total_cannot_be_rounded() -> None:
    problem = clean()
    exact = tuple(item.model_copy(update={"decimals": None}) for item in problem.lines)
    assert round_total(problem.model_copy(update={"lines": exact})) is None
