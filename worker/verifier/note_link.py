"""코드가 주석과 잇지 못한 본문 항목마다, 모델에 물어볼 주석 표의 자리를 고른다.

이름은 다르지만 당기나 전기 금액이 본문과 같은 자리만 고른다. 금액이 하나도 맞지 않는 자리는
모델이 잇더라도 맞는지 확인할 수 없어 묻지 않는다.
"""

from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from worker.parsing.model import Scope, XbrlReport
from worker.parsing.notes import FilingNotes, NoteTable
from worker.verifier.applicability import not_applicable
from worker.verifier.interval import total
from worker.verifier.note_amount import (
    NoteAmount,
    StatementItem,
    comparable_tables,
    is_carrying,
    is_linked,
    read_amounts,
    statement_items,
)
from worker.verifier.rule import Rule

YEARS = 2
# 항목 하나에 물을 자리의 수.
_MOST_SPOTS = 2
# 표시 단위로 네 자리가 안 되는 금액은 우연히 같은 일이 많다.
_FEWEST_UNITS = 1000


@dataclass(frozen=True, slots=True)
class NoteSpot:
    """당기와 전기 금액이 모두 적힌 주석 표의 한 자리."""

    # 몇 년 전 금액인지로 찾는다. 당기가 0이다.
    amounts: Mapping[int, NoteAmount]

    @property
    def table(self) -> NoteTable:
        return self.amounts[0].table

    @property
    def key(self) -> tuple[int, int]:
        """표의 줄 번호가 같은 자리가 없어 자리를 구분하는 값이 된다."""
        return self.amounts[0].row.line, self.amounts[0].column

    @property
    def names(self) -> tuple[str, ...]:
        """합계나 장부금액 같은 말을 뺀 줄과 열의 이름. 비어 있으면 표 전체의 합계다."""
        position = self.amounts[0].position
        return tuple(n for n in (*position.row, *position.column) if not is_carrying(n))

    def matching_years(self, amounts: Mapping[int, Decimal]) -> tuple[int, ...]:
        return tuple(y for y in range(YEARS) if y in amounts and self._shows(y, amounts[y]))

    def _shows(self, year: int, value: Decimal) -> bool:
        amount = self.amounts[year]
        unit = amount.interval.half_width * 2
        difference = abs(total((abs(value), -amount.value)))
        return amount.value > 0 and amount.value >= _FEWEST_UNITS * unit and difference <= unit


@dataclass(frozen=True, slots=True)
class NoteTables:
    """한 범위(연결·별도)의 본문 항목과 주석 금액."""

    rule: Rule
    scope: Scope
    file: str
    fiscal_end: date
    items: tuple[StatementItem, ...]
    amounts: tuple[NoteAmount, ...]

    @property
    def unlinked(self) -> tuple[StatementItem, ...]:
        return tuple(item for item in self.items if not is_linked(item, self.amounts))


def compared_notes(
    report: XbrlReport, rule: Rule, notes: FilingNotes | None
) -> Iterator[NoteTables]:
    """상세 태깅된 공시는 주석의 항목에도 표준 이름이 있어 이름으로 이을 일이 없다."""
    if notes is None or report.note_tables or not_applicable(report, rule):
        return
    for scope in rule.applies_to.scopes:
        items = statement_items(report, scope, notes.printed)
        fiscal_end = max((p.end for i in items for p, _ in i.amounts.values()), default=None)
        if fiscal_end is None or not rule.is_valid_on(fiscal_end):
            continue
        tables = comparable_tables(notes, rule, scope)
        amounts = tuple(a for table in tables for a in read_amounts(table, fiscal_end))
        yield NoteTables(rule, scope, notes.file, fiscal_end, tuple(items), amounts)


def amounts_of(item: StatementItem) -> dict[int, Decimal]:
    return {year: amount.value for year, (_, amount) in item.amounts.items()}


def note_spots(amounts: Iterable[NoteAmount]) -> tuple[NoteSpot, ...]:
    by_table: dict[object, dict[int, NoteAmount]] = defaultdict(dict)
    for amount in amounts:
        found = by_table[amount.position, amount.table.line]
        found.setdefault(amount.years_ago, amount)
    spots = []
    # 당기와 전기를 표 두 개로 나눈 경우. 같은 모양의 표가 더 있으면 어느 표의 전기인지 알 수 없다.
    single: dict[object, list[NoteAmount]] = defaultdict(list)
    for found in by_table.values():
        if all(year in found for year in range(YEARS)):
            spots.append(NoteSpot(found))
        else:
            for year, amount in found.items():
                if year < YEARS:
                    single[amount.position].append(amount)
    for pair in single.values():
        if sorted(amount.years_ago for amount in pair) == list(range(YEARS)):
            spots.append(NoteSpot({amount.years_ago: amount for amount in pair}))
    return tuple(sorted(spots, key=lambda spot: spot.key))


def spots_to_ask(amounts: Mapping[int, Decimal], spots: Sequence[NoteSpot]) -> tuple[NoteSpot, ...]:
    """두 기간이 모두 맞는 자리가 있으면 그것만, 없으면 한 기간만 맞는 자리. 합계 줄이 먼저다."""
    matched = [(len(spot.matching_years(amounts)), spot) for spot in spots]
    most = max((years for years, _ in matched), default=0)
    if not most:
        return ()
    found = sorted((s for years, s in matched if years == most), key=lambda s: bool(s.names))
    return tuple(found[:_MOST_SPOTS])
