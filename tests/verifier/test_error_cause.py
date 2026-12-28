from decimal import Decimal

from tests.training.samples import MILLION, broken, clean, line
from worker.verifier.error_cause import ErrorCause, explanations, is_possible
from worker.verifier.table import SumTable
from worker.verifier.two_errors import candidates


def _replaced(index: int, shown: int) -> SumTable:
    lines = list(clean().lines)
    lines[index] = lines[index].model_copy(update={"shown": Decimal(shown * MILLION)})
    return clean().model_copy(update={"lines": tuple(lines)})


def test_a_copied_prior_amount_is_possible_only_on_the_row_that_repeats_it() -> None:
    assert is_possible(broken(), ErrorCause.PRIOR, "R03")
    assert not is_possible(broken(), ErrorCause.PRIOR, "R02")
    assert not is_possible(broken(), ErrorCause.SIGN, "R03")


def test_each_cause_is_recognized() -> None:
    assert is_possible(_replaced(1, 862_000), ErrorCause.UNIT, "R02")
    assert is_possible(_replaced(1, 826), ErrorCause.TRANSPOSED, "R02")
    assert is_possible(_replaced(1, -862), ErrorCause.SIGN, "R02")
    assert is_possible(_replaced(1, 640), ErrorCause.SCOPE, "R02")


def test_either_swapped_row_is_possible() -> None:
    lines = list(clean().lines)
    lines[2], lines[3] = line("재고", 73, 377, 318), line("충당금", 415, 67, 55, weight=-1)
    swapped = clean().model_copy(update={"lines": tuple(lines)})
    assert is_possible(swapped, ErrorCause.LABEL, "R03")
    assert is_possible(swapped, ErrorCause.LABEL, "R04")


def test_swapped_names_without_the_prior_year_leave_no_trace() -> None:
    lines = [item.model_copy(update={"prior": None}) for item in clean().lines]
    lines[2], lines[3] = line("재고", 73), line("충당금", 415, weight=-1)
    table = clean().model_copy(update={"lines": tuple(lines)})
    assert is_possible(table, ErrorCause.LABEL, "R03")
    assert not any(e.traced for e in explanations(table) if e.cause is ErrorCause.LABEL)


def test_a_usually_unchanged_item_is_not_suspected_for_being_equal() -> None:
    lines = list(broken().lines)
    lines[2] = lines[2].model_copy(update={"concept": "ifrs-full_IssuedCapital"})
    table = broken().model_copy(update={"lines": tuple(lines)})
    assert not is_possible(table, ErrorCause.PRIOR, "R03")


def test_a_wrong_formula_breaks_both_years() -> None:
    lines = list(clean().lines)
    lines[3] = line("충당금", 73, 67, 55)
    table = clean().model_copy(update={"lines": tuple(lines)})
    assert is_possible(table, ErrorCause.FORMULA, "R04")
    assert not is_possible(table, ErrorCause.SIGN, "R02")


def test_a_wrong_formula_without_the_prior_year_leaves_no_trace() -> None:
    lines = [item.model_copy(update={"prior": None}) for item in clean().lines]
    lines[3] = line("충당금", 73, None, 55)
    table = clean().model_copy(update={"lines": tuple(lines)})
    (formula,) = [e for e in explanations(table) if e.cause is ErrorCause.FORMULA]
    assert not formula.traced


def test_an_empty_row_explains_nothing() -> None:
    lines = [*broken().lines, line("없는 금액", 0, 0, 0)]
    table = broken().model_copy(update={"lines": tuple(lines)})
    assert not is_possible(table, ErrorCause.PRIOR, "R05")


def test_a_row_outside_the_table_is_not_possible() -> None:
    assert not is_possible(broken(), ErrorCause.PRIOR, "R09")


def test_no_error_is_never_a_possible_cause() -> None:
    assert not is_possible(broken(), ErrorCause.NONE, "R03")


def test_a_missing_amount_is_the_empty_row_that_balances_the_table() -> None:
    table = _replaced(2, 0)
    assert is_possible(table, ErrorCause.MISSING, "R03")
    assert not is_possible(table, ErrorCause.MISSING, "R02")
    # 채워야 할 금액이 전기와 비슷해 흔적이 있다.
    (missing,) = [e for e in explanations(table) if e.cause is ErrorCause.MISSING]
    assert missing.traced


def test_an_amount_moved_from_another_row_is_told_apart_by_the_prior_year() -> None:
    # 재고(R03) 칸에 현금(R02)의 862를 옮겨 적었다. 어느 쪽을 고쳐도 합계는 맞는다.
    table = _replaced(2, 862)
    assert is_possible(table, ErrorCause.MOVED, "R03")
    assert is_possible(table, ErrorCause.MOVED, "R02")
    traced = {e.rows for e in explanations(table) if e.cause is ErrorCause.MOVED and e.traced}
    assert traced == {frozenset({2})}


def test_a_total_not_updated_for_one_item_points_at_the_total_and_the_item() -> None:
    table = _replaced(0, 1204 - 415)
    assert is_possible(table, ErrorCause.SUBTOTAL, "R01")
    assert is_possible(table, ErrorCause.SUBTOTAL, "R03")
    assert not is_possible(table, ErrorCause.SUBTOTAL, "R02")


def test_unlisted_is_never_a_possible_cause() -> None:
    assert not is_possible(_replaced(2, 0), ErrorCause.UNLISTED, "R03")


def test_an_empty_row_that_cannot_balance_the_table_is_not_a_missing_amount() -> None:
    # 1을 3배 항목 하나로 메우려면 1/3이 필요해 한 행의 잘못으로 볼 수 없다.
    lines = (line("합계", 1205), *clean().lines[1:], line("기타", 0, weight=3))
    table = clean().model_copy(update={"lines": lines})
    assert not is_possible(table, ErrorCause.MISSING, "R05")


def test_a_moved_amount_without_the_prior_year_leaves_no_trace() -> None:
    lines = tuple(item.model_copy(update={"prior": None}) for item in _replaced(2, 862).lines)
    table = clean().model_copy(update={"lines": lines})
    assert is_possible(table, ErrorCause.MOVED, "R03")
    assert not any(e.traced for e in explanations(table) if e.cause is ErrorCause.MOVED)


def test_a_traced_explanation_is_the_only_candidate() -> None:
    (only,) = candidates(broken())
    assert (only.cause, only.rows) == (ErrorCause.PRIOR, frozenset({2}))
