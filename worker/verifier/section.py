"""재무제표의 행이 어느 구역과 소계에 속하는지 금액을 더해 확인한다."""

import re
from collections.abc import Sequence
from decimal import Decimal

from worker.verifier.interval import total

# 현금흐름표의 활동별 구역과 재무상태표의 큰 분류. 자본은 제목 줄이 없는 표가 있어 부채총계
# 다음부터로 본다.
_SECTION = re.compile(r"(영업|투자|재무)활동.*현금흐름|(비?유동(?:자산|부채))|자본|부채총계")

type Amounts = tuple[Decimal, ...]


def sections(names: Sequence[str]) -> list[str]:
    """행마다 가장 가까운 위쪽 구역 제목. 구역이 없는 표는 빈 문자열이다."""
    found: list[str] = []
    current = ""
    for name in names:
        if match := _SECTION.fullmatch(name):
            current = match[1] or match[2] or "자본"
        found.append(current)
    return found


def subtotals(rows: Sequence[Amounts], tolerance: Decimal) -> list[frozenset[int]]:
    """행마다 그 행을 담은 소계 행의 번호.

    소계 행의 금액이 바로 아래나 바로 위에 이어진 행들의 합과 모든 기간에서 같을 때만 소계로 본다.
    유출액 소계 아래에 유출을 양수로 적는 표가 있어 합의 부호는 따지지 않는다.
    """
    last = len(rows) - 1
    above = _tops(rows, tolerance)
    below = _tops(rows[::-1], tolerance)[::-1]
    return [
        frozenset(tops) | {last - top for top in totals}
        for tops, totals in zip(above, below, strict=True)
    ]


def _tops(rows: Sequence[Amounts], tolerance: Decimal) -> list[set[int]]:
    """행마다 그 행보다 위에서 그 행까지 더한 소계의 번호. 소계 안의 소계는 한 번만 더한다."""
    ends: dict[int, int] = {}
    for top in reversed(range(len(rows))):
        if not any(rows[top]):
            continue
        members: list[int] = []
        at = top + 1
        while at < len(rows):
            members.append(at)
            at = ends.get(at, at + 1)
            if _adds_up(rows[top], [rows[m] for m in members], tolerance):
                ends[top] = at
                break
    holders: list[set[int]] = [set() for _ in rows]
    for top, end in ends.items():
        for row in range(top + 1, end):
            holders[row].add(top)
    return holders


def _adds_up(top: Amounts, rows: Sequence[Amounts], tolerance: Decimal) -> bool:
    allowed = tolerance * (len(rows) + 1)
    sums = [total(column) for column in zip(*rows, strict=True)]
    return any(
        all(
            abs(total((value, -sign * amount))) <= allowed
            for value, amount in zip(top, sums, strict=True)
        )
        for sign in (1, -1)
    )
