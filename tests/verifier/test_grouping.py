from collections.abc import Sequence
from decimal import Decimal

from worker.verifier.grouping import Amounts, Group, chosen_group, matching_groups


def _lines(*rows: tuple[int, int], tolerance: str = "0.5") -> list[Amounts]:
    return [Amounts((Decimal(a), Decimal(b)), Decimal(tolerance)) for a, b in rows]


def _find(
    printed: Sequence[tuple[int, int]], audited: Sequence[tuple[int, int]], tolerance: str = "0.5"
) -> tuple[Group, ...]:
    """본문의 첫 줄을 담은 묶음."""
    mine, theirs = _lines(*printed, tolerance=tolerance), _lines(*audited, tolerance=tolerance)
    return matching_groups(mine, theirs, 0)


def test_line_split_in_the_other_document() -> None:
    assert _find([(100, 90)], [(60, 50), (7, 7), (40, 40)]) == (Group((0,), (0, 2)),)


def test_lines_joined_in_the_other_document() -> None:
    assert _find([(100, 90), (-3, -2), (50, 5)], [(97, 88)]) == (Group((0, 1), (0,)),)


def test_amounts_classified_differently_between_two_lines() -> None:
    assert _find([(100, 90), (20, 30)], [(70, 60), (50, 60)]) == (Group((0, 1), (0, 1)),)


def test_both_years_must_match() -> None:
    assert _find([(100, 90)], [(60, 50), (40, 43)]) == ()


def test_outflows_written_as_positive_amounts() -> None:
    assert _find([(-100, -90)], [(60, 50), (40, 40)]) == (Group((0,), (0, 1), opposite=True),)


def test_group_does_not_hold_a_smaller_group() -> None:
    """(5, 5)끼리는 이미 맞으므로 더해도 새로운 설명이 아니다."""
    assert _find([(100, 90), (5, 5)], [(60, 50), (40, 40), (5, 5)]) == (Group((0,), (0, 1)),)


def test_every_possible_group_is_returned() -> None:
    found = _find([(100, 90)], [(60, 50), (40, 40), (70, 70), (30, 20)])
    assert found == (Group((0,), (0, 1)), Group((0,), (2, 3)))


def test_lines_of_one_document_that_cancel_out_are_not_a_group() -> None:
    assert _find([(100, 90), (-100, -90)], [(70, 70)]) == ()


def test_group_has_four_lines_at_most() -> None:
    assert _find([(100, 90)], [(10, 20), (20, 30), (70, 40)]) == (Group((0,), (0, 1, 2)),)
    assert _find([(100, 90)], [(10, 20), (20, 30), (30, 15), (40, 25)]) == ()


def test_rounding_of_every_line_is_allowed() -> None:
    """줄마다 반올림한 오차가 쌓인다. 세 줄이면 단위의 1.5배까지다."""
    assert _find([(100, 90)], [(60, 50), (41, 40)]) == (Group((0,), (0, 1)),)
    assert _find([(100, 90)], [(60, 50), (42, 40)]) == ()
    assert _find([(100, 90)], [(60, 50), (41, 40)], tolerance="0") == ()


def _chosen(
    printed: Sequence[tuple[int, int]],
    audited: Sequence[tuple[int, int]],
    mine: Sequence[int],
    theirs: Sequence[int],
) -> Group | None:
    return chosen_group(_lines(*printed), _lines(*audited), mine, theirs, 0)


def test_chosen_lines_may_be_more_than_the_search_covers() -> None:
    audited = [(10, 20), (20, 30), (30, 15), (40, 25)]
    assert _chosen([(100, 90)], audited, [0], [0, 1, 2, 3]) == Group((0,), (0, 1, 2, 3))
    flipped = [(-a, -b) for a, b in audited]
    assert _chosen([(100, 90)], flipped, [0], [0, 1, 2, 3]) == Group(
        (0,), (0, 1, 2, 3), opposite=True
    )


def test_chosen_lines_that_do_not_add_up() -> None:
    assert _chosen([(100, 90)], [(60, 50), (40, 60)], [0], [0, 1]) is None
    assert _chosen([(100, 90)], [(60, 50)], [], []) is None


def test_needless_lines_are_dropped_from_the_choice() -> None:
    """(5, 5)는 두 문서에서 서로 지워지고 (900, 7)은 맞는 데 쓰이지 않는다."""
    printed, audited = [(100, 90), (5, 5)], [(60, 50), (40, 40), (5, 5), (900, 7)]
    assert _chosen(printed, audited, [0, 1], [0, 1, 2, 3]) == Group((0,), (0, 1))


def test_a_choice_that_holds_several_groups_is_not_narrowed() -> None:
    audited = [(60, 50), (40, 40), (70, 70), (30, 20)]
    assert _chosen([(100, 90)], audited, [0], [0, 1, 2, 3]) is None


def test_chosen_lines_of_one_document_that_cancel_out_are_not_a_group() -> None:
    assert _chosen([(100, 90), (-100, -90)], [(70, 70)], [0, 1], [0]) is None
