from decimal import Decimal

from tests.training.samples import MILLION, broken, clean, line
from worker.verifier.error_cause import ErrorCause, explanations, is_possible
from worker.verifier.table import SumTable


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
