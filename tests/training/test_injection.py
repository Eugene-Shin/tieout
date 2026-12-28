import random
from decimal import Decimal

import pytest

from tests.training.samples import MILLION, clean, line
from training.inject.calculation import LISTED, inject, inject_two, is_decidable, round_total
from training.problem import Cause, Problem
from worker.verifier.error_cause import explanations
from worker.verifier.finding import Verdict
from worker.verifier.two_errors import candidates

CAUSES = list(LISTED)


def injected(problem: Problem, cause: Cause, seed: int = 0) -> Problem | None:
    return inject(problem, cause, random.Random(seed))  # noqa: S311


def with_lines(problem: Problem, **changed: object) -> Problem:
    """행 번호(r2 등)로 줄을 바꾼다."""
    lines = list(problem.lines)
    for name, new in changed.items():
        lines[int(name[1:]) - 1] = new  # type: ignore[call-overload]
    return problem.model_copy(update={"lines": tuple(lines)})


@pytest.mark.parametrize("cause", CAUSES)
def test_an_injected_error_can_be_told_from_the_table(cause: Cause) -> None:
    broken = injected(clean(), cause)
    assert broken is not None
    assert broken.cause is cause
    assert broken.rows
    assert broken.finding().verdict is not Verdict.CONSISTENT
    assert is_decidable(broken)
    truth = {broken.row_ids.index(row) for row in broken.rows}
    assert any(e.cause is cause and e.rows == truth for e in explanations(broken))


def test_a_wrong_formula_leaves_the_amounts_and_breaks_the_prior_year_too() -> None:
    broken = injected(clean(), Cause.FORMULA)
    assert broken is not None
    assert [i.shown for i in broken.lines] == [i.shown for i in clean().lines]
    changed = [
        number
        for number, (new, old) in enumerate(zip(broken.lines, clean().lines, strict=True))
        if new.weight != old.weight
    ]
    assert [broken.row_ids[i] for i in changed] == [broken.row]
    previous = broken.previous()
    assert previous is not None
    assert previous.has_error()


def test_swapped_names_accept_either_row() -> None:
    broken = injected(clean(), Cause.LABEL)
    assert broken is not None
    first, second = (broken.row_ids.index(row) for row in broken.rows)
    assert broken.lines[first].shown == clean().lines[second].shown
    assert broken.lines[second].shown == clean().lines[first].shown


def test_a_sign_error_is_not_confused_with_a_wrong_formula() -> None:
    """당기만 보면 둘은 같은 차이를 만든다. 전기가 맞으면 계산식은 맞다."""
    broken = injected(clean(), Cause.SIGN)
    assert broken is not None
    assert Cause.FORMULA not in {e.cause for e in explanations(broken)}


def test_sign_and_formula_cannot_be_told_apart_without_the_prior_year() -> None:
    lines = tuple(item.model_copy(update={"prior": None}) for item in clean().lines)
    problem = clean().model_copy(update={"lines": lines})
    for seed in range(5):
        broken = injected(problem, Cause.SIGN, seed)
        # 합계 자신의 부호는 계산식과 헷갈리지 않는다.
        assert broken is None or broken.row == "R01"
    assert injected(problem, Cause.FORMULA) is None


def test_the_injected_row_is_not_always_the_same() -> None:
    rows = {broken.row for seed in range(20) if (broken := injected(clean(), Cause.UNIT, seed))}
    assert len(rows) > 1


def test_two_rows_equal_to_the_prior_year_are_ambiguous() -> None:
    problem = with_lines(clean(), r2=line("현금", 862, 862, 640))
    for seed in range(5):
        broken = injected(problem, Cause.PRIOR, seed)
        assert broken is None


def test_unchanged_capital_does_not_hide_a_copied_amount() -> None:
    """자본금은 전기와 같은 것이 보통이다. 다른 행이 전기와 같으면 그쪽이 의심스럽다."""
    capital = line("현금", 862, 862, 640).model_copy(update={"concept": "ifrs-full_IssuedCapital"})
    rows = {
        broken.row
        for seed in range(20)
        if (broken := injected(with_lines(clean(), r2=capital), Cause.PRIOR, seed))
    }
    assert rows
    assert "R02" not in rows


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


def test_an_unlisted_error_leaves_its_row_out_of_every_explanation() -> None:
    # 현금은 원래 전기와 같은 금액이라 코드가 전기 수치 복사로 의심할 수 있다.
    problem = with_lines(clean(), r2=line("현금", 862, 862, 640))
    broken = injected(problem, Cause.UNLISTED)
    assert broken is not None
    assert (broken.row, broken.rows) == (None, ())
    assert broken.changed is not None
    changed = broken.row_ids.index(broken.changed)
    found = explanations(broken)
    assert found
    assert all(changed not in e.rows for e in found)


def test_an_unlisted_error_needs_a_wrong_guess_to_be_worth_asking() -> None:
    # 코드가 아무 설명도 찾지 못하면 서비스는 모델에 묻지 않는다.
    assert injected(clean(), Cause.UNLISTED) is None


def test_a_total_not_updated_takes_the_item_or_the_total() -> None:
    broken = injected(clean(), Cause.SUBTOTAL)
    assert broken is not None
    assert broken.partner == "R01"
    item = broken.row_ids.index(broken.row or "")
    assert (
        broken.lines[0].shown
        == clean().lines[0].shown - clean().lines[item].shown * clean().lines[item].weight
    )


def test_an_ambiguous_error_keeps_the_changed_row_among_several_candidates() -> None:
    # 현금이 원래 전기와 같아, 재고를 바꾸면 현금의 전기 수치 복사도 함께 성립할 수 있다.
    problem = with_lines(clean(), r2=line("현금", 862, 862, 640))
    for seed in range(20):
        broken = injected(problem, Cause.AMBIGUOUS, seed)
        if broken is not None:
            break
    assert broken is not None
    assert (broken.row, broken.rows) == (None, ())
    best = candidates(broken)
    assert len(best) > 1
    assert any(broken.row_ids.index(broken.changed or "") in e.rows for e in best)


def test_a_table_with_one_explanation_is_not_ambiguous() -> None:
    assert not is_decidable(
        injected(clean(), Cause.PRIOR).model_copy(  # type: ignore[union-attr]
            update={"cause": Cause.AMBIGUOUS, "row": None}
        )
    )


def test_two_errors_keep_the_explained_one_as_the_answer() -> None:
    problem = in_thousands(with_lines(clean(), r4=line("충당금", 73, 67, 55, weight=-1)))
    rng = random.Random(3)  # noqa: S311
    broken = next(b for _ in range(30) if (b := inject_two(problem, rng)) is not None)
    assert broken.second is not None
    assert broken.second != broken.changed
    (only,) = candidates(broken)
    assert only.cause is broken.cause
    assert only.rows == frozenset(broken.row_ids.index(r) for r in broken.rows)
    # 설명된 행만 고쳐서는 합계가 맞지 않는다.
    assert broken.lines[0].shown != clean().lines[0].shown or broken.has_error()


def in_thousands(problem: Problem) -> Problem:
    lines = tuple(item.model_copy(update={"decimals": -3}) for item in problem.lines)
    return problem.model_copy(update={"lines": lines})


def test_two_errors_are_not_made_in_tables_rounded_to_millions() -> None:
    assert inject_two(clean(), random.Random(0)) is None  # noqa: S311
