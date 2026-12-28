from decimal import Decimal

from worker.parsing.model import Precision
from worker.verifier.interval import Interval, sum_intervals


def test_half_unit_follows_the_disclosure_unit() -> None:
    assert Interval.of(Decimal(5_000_000), Precision(-6)).half_width == 500_000
    assert Interval.of(Decimal(5_000), Precision(-3)).half_width == 500
    assert Interval.of(Decimal("1.25"), Precision(2)).half_width == Decimal("0.005")
    assert Interval.of(Decimal(7), Precision(None)).half_width == 0


def test_tolerance_grows_with_the_number_of_items() -> None:
    item = Interval.of(Decimal(1_000_000), Precision(-6))
    assert sum_intervals([item] * 4).half_width == 2_000_000


def test_negative_weight_keeps_the_interval_ordered() -> None:
    assert Interval(Decimal(1), Decimal(3)).scaled(Decimal(-1)) == Interval(
        Decimal(-3), Decimal(-1)
    )


def test_touching_ends_overlap() -> None:
    left, right = Interval(Decimal(0), Decimal(1)), Interval(Decimal(1), Decimal(2))
    assert left.overlaps(right)
    assert left.intersection(right) == Interval(Decimal(1), Decimal(1))


def test_large_amounts_are_exact() -> None:
    # 기본 Decimal 정밀도(28자리)를 넘어도 끝자리가 사라지지 않는다.
    value = Decimal("9" * 40)
    doubled = Decimal("1" + "9" * 39 + "8")
    assert sum_intervals([Interval(value, value)] * 2) == Interval(doubled, doubled)
