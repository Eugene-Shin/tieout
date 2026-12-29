"""보고서 본문의 재무제표 행과 감사보고서의 행을 짝짓는다. 확실하지 않으면 짝짓지 않는다."""

import re
from collections.abc import Sequence
from decimal import Decimal
from difflib import SequenceMatcher

from worker.parsing.audited import YEARS, AuditedRow
from worker.parsing.document import Cell
from worker.parsing.statements import PrintedCell, PrintedRow
from worker.verifier.interval import Interval
from worker.verifier.section import sections, subtotals

# `Ⅰ.`, `(1)`, `가.`, `①`처럼 회사마다 다르게 붙이는 번호.
_NUMBERING = re.compile(
    r"\s*(?:(?:\d+|[Ⅰ-Ⅻ]+|[IVXⅩ]+|[가-하])\s*[.．)]|\(\s*(?:\d+|[가-하])\s*\)|[①-⑳])\s*"
)
# 주석 번호와 (손실) 같은 괄호, 띄어쓰기, 문장 부호.
_DECORATION = re.compile(r"\([^)]*\)|\[[^\]]*\]|[^0-9A-Za-z가-힣]|^연결")

# 이익과 손실을 함께 담는 이름과, 이익이나 손실 한쪽의 이름.
_GAIN_OR_LOSS = re.compile(r"손익|이익\s*\(\s*손실\s*\)|손실\s*\(\s*이익\s*\)")
_GAIN_LOSS_WORD = re.compile(r"손익|이익|손실")

# 기타포괄손익누적액과 기타포괄손익누계액처럼 같은 항목을 조금 다르게 적은 이름의 비율.
_SIMILAR = 0.6


def plain_name(label: str) -> str:
    while match := _NUMBERING.match(label):
        label = label[match.end() :]
    return _DECORATION.sub("", _DECORATION.sub("", label))


def pair_rows(printed: Sequence[PrintedRow], audited: Sequence[AuditedRow]) -> dict[int, int]:
    """본문 행의 번호마다 감사보고서 행의 번호.

    이름이 같은 행을 순서대로 짝짓는다. 남은 행은 두 기간의 금액이 모두 같은 행이 하나뿐일 때만
    짝짓는다.
    """
    pairs: dict[int, int] = {}
    names = ([plain_name(r.label) for r in printed], [plain_name(r.label) for r in audited])
    for block in SequenceMatcher(None, *names, autojunk=False).get_matching_blocks():
        pairs.update((block.a + i, block.b + i) for i in range(block.size))
    for i, j in list(pairs.items()):
        if not same_amounts(printed[i], audited[j]):
            pairs[i] = _repaired(printed, audited, names, i, j)
    for i, row in enumerate(printed):
        if i not in pairs:
            taken = set(pairs.values())
            same = [
                j for j, other in enumerate(audited) if j not in taken and same_amounts(row, other)
            ]
            if len(same) == 1:
                pairs[i] = same[0]
    return pairs


def _repaired(
    printed: Sequence[PrintedRow],
    audited: Sequence[AuditedRow],
    names: tuple[list[str], list[str]],
    i: int,
    j: int,
) -> int:
    """이름으로 짝지은 행의 금액이 다르면 이름과 두 기간의 금액이 모두 같은 행으로 바꾼다.

    그런 행이 없으면 금액이 모두 같은 하나뿐인 행으로 바꾼다. 한 기간만 다르면 바로 앞뒤 행까지 모두
    맞을 때만 바꾼다. 이름이 서로 바뀐 행은 그대로 둔다.
    """
    same = [k for k, other in enumerate(audited) if same_amounts(printed[i], other)]
    named = [k for k in same if names[1][k] == names[0][i]]
    if len(named) == 1:
        return named[0]
    if len(same) != 1:
        return j
    if not differs_always(printed[i], audited[j]):
        return same[0] if _is_misnamed_twin(printed, audited, i, j, same[0]) else j
    if swapped_label(printed, audited, printed[i], audited[j]):
        return j
    return same[0]


def _is_misnamed_twin(
    printed: Sequence[PrintedRow], audited: Sequence[AuditedRow], i: int, j: int, k: int
) -> bool:
    """이름으로 짝지은 j는 한 기간만 맞고, k는 두 기간과 바로 앞뒤 행까지 모두 맞는지.

    순이익과 총포괄손익의 비지배지분처럼 이름이 비슷한 두 행은 한 기간의 금액이 우연히 같을 수 있다.
    """
    close = {_is_close(printed[i], audited[j], year) for year in range(YEARS)}
    return close == {True, False} and all(
        0 <= i + step < len(printed)
        and 0 <= k + step < len(audited)
        and same_amounts(printed[i + step], audited[k + step])
        for step in (-1, 1)
    )


def swapped_label(
    printed: Sequence[PrintedRow],
    audited: Sequence[AuditedRow],
    mine: PrintedRow,
    theirs: AuditedRow,
) -> str | None:
    """mine의 금액이 감사보고서의 다른 이름에, 그 이름의 본문 행에 theirs의 금액이 있으면 그 이름.

    두 문서가 같은 항목을 다르게 부르는 것과 구분하려고 본문에 비슷한 이름의 행이 있는지 본다.
    그 행의 이름이 theirs에 더 가까우면 theirs의 제 짝이라 바뀐 것이 아니다. 두 문서 모두에서 두
    행이 같은 구역에 있고 같은 소계로 금액이 맞을 때만 바뀐 것으로 본다. 이익과 손실을 적는 방식만
    다른 이름은 같은 항목이라 바뀐 것으로 보지 않는다.
    """
    holders = [row for row in printed if same_amounts(row, theirs)]
    for other in audited:
        if _is_same_item(mine.label, other.label):
            continue
        if same_amounts(mine, other) and any(
            _likeness(name, other) >= max(_SIMILAR, _likeness(name, theirs))
            and _shares_subtotal(printed, audited, (mine, holder), (other, theirs))
            for holder in holders
            if (name := plain_name(holder.label))
        ):
            return other.label
    return None


def _is_same_item(label: str, other: str) -> bool:
    """중단영업이익(손실)과 중단영업손실처럼 이익과 손실을 적는 방식만 다른 이름인지."""
    if not (_GAIN_OR_LOSS.search(label) or _GAIN_OR_LOSS.search(other)):
        return False
    stems = [_GAIN_LOSS_WORD.sub("", plain_name(name)) for name in (label, other)]
    return stems[0] == stems[1]


def _shares_subtotal(
    printed: Sequence[PrintedRow],
    audited: Sequence[AuditedRow],
    mine: tuple[PrintedRow, PrintedRow],
    theirs: tuple[AuditedRow, AuditedRow],
) -> bool:
    """두 문서에서 두 행이 같은 구역에 있고, 두 행을 함께 담은 소계가 맞는지."""
    places: list[str] = []
    for rows, pair, amounts, unit in (
        (printed, mine, [_amounts(r) for r in printed], printed[0].cells[0].precision),
        (audited, theirs, [_amounts(r) for r in audited], audited[0].precision),
    ):
        first, second = (next(i for i, r in enumerate(rows) if r is row) for row in pair)
        named = sections([plain_name(row.label) for row in rows])
        held = subtotals(amounts, Interval.of(Decimal(0), unit).half_width)
        if not held[first] & held[second]:
            return False
        places += [named[first], named[second]]
    return len(set(places)) == 1


def _amounts(row: PrintedRow | AuditedRow) -> tuple[Decimal, ...]:
    cells = [
        cell_at(row, year) if isinstance(row, PrintedRow) else row.cells[year]
        for year in range(YEARS)
    ]
    return tuple((cell and cell.value) or Decimal(0) for cell in cells)


def _likeness(name: str, row: AuditedRow) -> float:
    return SequenceMatcher(None, name, plain_name(row.label)).ratio()


def differs_always(printed: PrintedRow, audited: AuditedRow) -> bool:
    """두 기간의 금액이 크기까지 모두 다른지."""
    relations = [_is_close(printed, audited, year) for year in range(YEARS)]
    return relations == [False] * YEARS


def _is_close(printed: PrintedRow, audited: AuditedRow, year: int) -> bool | None:
    """한 기간의 금액 크기가 같은지. 둘 중 하나에 그 기간이 없으면 None."""
    mine, theirs = cell_at(printed, year), audited.cells[year]
    if mine is None or theirs is None:
        return None
    value, other = abs(mine.value or Decimal(0)), abs(theirs.value or Decimal(0))
    return Interval.of(value, mine.precision).overlaps(Interval.of(other, audited.precision))


def same_amounts(printed: PrintedRow, audited: AuditedRow) -> bool:
    """두 기간의 금액이 크기까지 모두 같은지. 모두 0이면 같다고 보지 않는다."""
    close = [_is_close(printed, audited, year) for year in range(YEARS)]
    shown = any(cell.value for cell in printed.cells if cell.years_ago < YEARS)
    return shown and True in close and False not in close


def cell_at(row: PrintedRow, year: int) -> PrintedCell | None:
    return next((cell for cell in row.cells if cell.years_ago == year), None)


def is_unreadable(cell: PrintedCell | Cell) -> bool:
    return bool(cell.text) and cell.value is None
