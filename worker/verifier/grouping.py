"""두 문서가 같은 금액을 다른 줄로 나누거나 합쳐 적었는지 금액으로 찾는다.

본문의 몇 줄과 감사보고서의 몇 줄을 더해 두 기간이 모두 같아지는 묶음을 찾는다. 한 기간만 맞는
묶음은 우연히도 생기지만, 두 기간이 모두 우연히 맞는 일은 드물다(docs/source-amount-check.md).
"""

from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from itertools import combinations

# 줄이 많을수록 우연히 맞기 쉽고 사람이 확인하기도 어렵다.
_MAX_LINES = 4


@dataclass(frozen=True, slots=True)
class Amounts:
    """한 줄의 당기와 전기 금액."""

    values: tuple[Decimal, Decimal]
    tolerance: Decimal


@dataclass(frozen=True, slots=True)
class Group:
    """더하면 서로 같은 본문 줄과 감사보고서 줄의 번호."""

    printed: tuple[int, ...]
    audited: tuple[int, ...]
    # 크기는 같고 부호만 반대. 현금 유출을 양수로 적는 감사보고서가 있다.
    opposite: bool = False


def matching_groups(
    printed: Sequence[Amounts], audited: Sequence[Amounts], target: int
) -> tuple[Group, ...]:
    """본문의 target 줄을 담은 묶음. 더 작은 묶음을 품은 것은 뺀다."""
    found: dict[frozenset[int], Group] = {}
    for sign in (-1, 1):
        # 감사보고서 줄의 부호를 바꿔 모두 더하면 0이 되는 묶음을 찾는다.
        lines = [*printed, *(_scaled(line, sign) for line in audited)]
        for members in _zero_sums(lines, target):
            theirs = tuple(i - len(printed) for i in members if i >= len(printed))
            if theirs and not any(smaller <= set(members) for smaller in found):
                mine = tuple(i for i in members if i < len(printed))
                found[frozenset(members)] = Group(mine, theirs, opposite=sign > 0)
    return tuple(found.values())


def _scaled(line: Amounts, sign: int) -> Amounts:
    current, prior = line.values
    return Amounts((current * sign, prior * sign), line.tolerance)


def _zero_sums(lines: Sequence[Amounts], target: int) -> list[tuple[int, ...]]:
    """target을 담고 더하면 0인 줄 번호. 줄이 적은 것부터."""
    others = [i for i in range(len(lines)) if i != target]
    order = sorted(others, key=lambda i: lines[i].values[0])
    amounts = [lines[i].values[0] for i in order]
    widest = max((lines[i].tolerance for i in others), default=Decimal(0))
    found: list[tuple[int, ...]] = []
    for size in range(_MAX_LINES - 1):
        for some in combinations(others, size):
            chosen = [lines[i] for i in (target, *some)]
            current = sum((line.values[0] for line in chosen), Decimal(0))
            prior = sum((line.values[1] for line in chosen), Decimal(0))
            tolerance = sum((line.tolerance for line in chosen), Decimal(0))
            # 마지막 한 줄은 필요한 금액으로 바로 찾는다.
            start = bisect_left(amounts, -current - tolerance - widest)
            end = bisect_right(amounts, -current + tolerance + widest)
            for last in order[start:end]:
                allowed = tolerance + lines[last].tolerance
                if (not some or last > some[-1]) and all(
                    abs(added + value) <= allowed
                    for added, value in zip((current, prior), lines[last].values, strict=True)
                ):
                    found.append(tuple(sorted((target, *some, last))))
    return found
