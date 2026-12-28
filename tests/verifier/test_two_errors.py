from decimal import Decimal

from tests.training.samples import MILLION, clean, line
from worker.verifier.error_cause import ErrorCause, is_possible
from worker.verifier.table import SumTable
from worker.verifier.two_errors import (
    has_partners,
    is_supported,
    partners,
    rules_out_a_stale_total,
)


def _shown(*values: int, decimals: int = -3) -> SumTable:
    lines = tuple(
        item.model_copy(update={"shown": Decimal(value * MILLION), "decimals": decimals})
        for item, value in zip(clean().lines, values, strict=True)
    )
    return clean().model_copy(update={"lines": lines})


def _found(table: SumTable, cause: ErrorCause, row: str) -> set[tuple[ErrorCause, frozenset[int]]]:
    return {(e.cause, e.rows) for e in partners(table, cause, row)}


def test_two_corrections_together_balance_the_table() -> None:
    # 현금은 천 배로, 재고는 두 자리를 바꿔 적었다.
    table = _shown(1204, 862_000, 145, 73)
    assert not is_possible(table, ErrorCause.UNIT, "R02")
    assert _found(table, ErrorCause.UNIT, "R02") == {(ErrorCause.TRANSPOSED, frozenset({2}))}
    assert _found(table, ErrorCause.TRANSPOSED, "R03") == {(ErrorCause.UNIT, frozenset({1}))}
    assert not _found(table, ErrorCause.UNIT, "R03")
    assert not _found(table, ErrorCause.SIGN, "R02")
    assert has_partners(table)
    assert is_supported(table, ErrorCause.UNIT, "R02")
    assert not is_supported(table, ErrorCause.SIGN, "R02")


def test_a_total_missing_one_item_can_be_the_second_error() -> None:
    # 재고를 더하기 전의 합계를 적었고 현금의 부호가 반대다.
    table = _shown(789, -862, 415, 73)
    assert (ErrorCause.SUBTOTAL, frozenset({0, 2})) in _found(table, ErrorCause.SIGN, "R02")


def test_swapped_names_can_be_the_second_error() -> None:
    # 재고와 충당금의 이름을 바꿔 붙였고 현금은 천 배로 적었다.
    table = _shown(1204, 862_000, 73, 415)
    assert (ErrorCause.LABEL, frozenset({2, 3})) in _found(table, ErrorCause.UNIT, "R02")


def test_a_wrong_formula_must_also_balance_the_prior_year() -> None:
    lines = list(_shown(1204, 862_000, 415, 73).lines)
    lines[3] = lines[3].model_copy(update={"weight": Decimal(1)})
    table = clean().model_copy(update={"lines": tuple(lines)})
    formula = (ErrorCause.FORMULA, frozenset({3}))
    assert formula in _found(table, ErrorCause.UNIT, "R02")
    # 전기가 지금 계산식으로 맞으면 계산식은 틀리지 않았다.
    assert formula not in _found(_shown(1204, 862_000, 415, -73), ErrorCause.UNIT, "R02")
    # 계산식을 고쳐도 전기가 맞지 않는다.
    lines[1] = lines[1].model_copy(update={"prior": Decimal(1)})
    table = clean().model_copy(update={"lines": tuple(lines)})
    assert formula not in _found(table, ErrorCause.UNIT, "R02")
    # 전기가 없으면 가릴 수 없다.
    lines[1] = lines[1].model_copy(update={"prior": None})
    table = clean().model_copy(update={"lines": tuple(lines)})
    assert formula in _found(table, ErrorCause.UNIT, "R02")


def test_amounts_in_millions_are_too_coarse_to_check_two_corrections() -> None:
    table = _shown(1204, 862_000, 145, 73, decimals=-6)
    assert not partners(table, ErrorCause.UNIT, "R02")


def test_repeated_items_are_left_alone() -> None:
    """같은 항목이 두 번 나오면 합계를 단순히 더해 확인할 수 없다."""
    lines = (*_shown(1204, 862_000, 145, 73).lines, line("현금", 0))
    assert not partners(clean().model_copy(update={"lines": lines}), ErrorCause.UNIT, "R02")


def test_only_a_correction_with_a_known_amount_rules_out_a_stale_total() -> None:
    table = _shown(1204, 862_000, 415, 73)
    assert rules_out_a_stale_total(table, ErrorCause.UNIT)
    for cause in (ErrorCause.PRIOR, ErrorCause.SCOPE, ErrorCause.MISSING, ErrorCause.MOVED):
        assert not rules_out_a_stale_total(table, cause)
    coarse = _shown(1204, 862_000, 415, 73, decimals=-6)
    assert not rules_out_a_stale_total(coarse, ErrorCause.UNIT)


def test_two_corrections_never_touch_the_same_row() -> None:
    # 1,205에서 단위를 고치는 것(+1,203,795)과 부호를 바꾸는 것(-2,410)을 함께 하면 맞는 표.
    lines = list(_shown(1205, 862, 415, 73).lines)
    lines[1] = lines[1].model_copy(update={"shown": Decimal(1_202_248_000_000)})
    table = clean().model_copy(update={"lines": tuple(lines)})
    assert not partners(table, ErrorCause.SIGN, "R01")


def test_a_unit_correction_leaves_no_fraction_of_a_won() -> None:
    lines = list(_shown(1204, 862_000, 145, 73).lines)
    lines[1] = lines[1].model_copy(update={"shown": Decimal(862_000_000_001)})
    table = clean().model_copy(update={"lines": tuple(lines)})
    assert not partners(table, ErrorCause.UNIT, "R02")


def test_an_empty_row_is_not_a_second_error() -> None:
    lines = (*_shown(1204, 862_000, 415, 73).lines, line("기타", 0).model_copy())
    lines = tuple(item.model_copy(update={"decimals": -3}) for item in lines)
    assert not partners(clean().model_copy(update={"lines": lines}), ErrorCause.UNIT, "R02")
