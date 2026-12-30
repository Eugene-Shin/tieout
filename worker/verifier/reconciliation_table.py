"""종전 기준(제1001호)과 제1118호의 차이를 적은 주석 표를 읽는다. 맞는지는 판정하지 않는다.

두 가지를 읽는다. 하나는 두 영업손익의 차이를 항목별로 적은 표(문단 한132.4)이고, 하나는 손익계산서
항목마다 종전 금액, 조정, 새 금액을 적은 표(문단 C3, C5)다. 정해진 양식이 없어 줄과 열의 이름으로
찾고, 하나라도 확실하지 않으면 이유를 남기고 쓰지 않는다.
"""

import re
from calendar import monthrange
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from worker.parsing.document import Cell
from worker.parsing.model import Fact, Period, Scope, SourceLocation, XbrlReport
from worker.parsing.notes import (
    FilingNotes,
    NotePeriod,
    NoteTable,
    read_caption_period,
    read_period,
)
from worker.verifier.calculation import SCOPE_AXIS, SCOPE_MEMBERS, Amount, Unusable, amount_of
from worker.verifier.interval import Interval

# DART 택사노미 2027-01-31의 조정표. 실제로 태깅한 공시는 아직 없어 이 모양은 추정이다.
COMPONENTS_AXIS = "dart_OperatingProfitReconciliationComponentsAxis"
NEW_MEMBER = "dart_KIFRS1118Member"
OLD_MEMBER = "dart_KIFRS1001Member"

_PROFIT = r"영업(?:이익|손익|손실)(?:\((?:이익|손실)\))?"
_OLD_PROFIT = re.compile(rf".*(?:1001호|종전|이전).*{_PROFIT}")
_NEW_PROFIT = re.compile(rf"(?:.*1118호.*)?{_PROFIT}")
_NUMBERING = re.compile(r"^(?:\d{1,2}\.|[Ⅰ-Ⅻ]\.?|\(\d{1,2}\))|\((?:주\d*|\*\d*)\)$")
_SUBTOTAL = re.compile(r".*(?:합계액?|소계|총계|조정(?:금액|총액|액))|계|[①-⑳].*")
_IN_BRACKETS = re.compile(r"\([^()]*\)")

_OLD_COLUMN = re.compile(r"1001호|종전")
_NEW_COLUMN = re.compile(r"1118호")
_BEFORE_COLUMN = re.compile(r"조정전(?!기)")
_AFTER_COLUMN = re.compile(r"조정후")
_ADJUSTMENT_COLUMN = re.compile(r"조정|차이")
_STANDARD_NAME = re.compile(r"1001호|1118호")
_COLUMN_CODES = {"old": "o", "adjustment": "a", "new": "n"}
_TEXT_COLUMN = re.compile(r"항목|참조|주석")
_DIGIT = re.compile(r"\d")

_SPAN = re.compile(r"\((?:누적(?:기간)?|3개월(?:간)?)\)|누적(?:기간)?|3개월(?:간)?")
# 1분기의 가장 긴 날수. 이 안이면 3개월 금액과 누적 금액이 같다.
_ONE_QUARTER = 92
_SHORTEST_YEAR = 350


@dataclass(frozen=True, slots=True)
class Entry:
    label: str
    value: Decimal
    interval: Interval
    location: SourceLocation
    concept: str = ""


@dataclass(frozen=True, slots=True)
class ProfitTable:
    """한 기간의 두 영업손익과 그 사이의 조정 항목."""

    scope: Scope
    # 표에서 알 수 없으면 None. 한 표 안의 합계는 기간을 몰라도 확인할 수 있다.
    period: Period | None
    new: Entry
    old: Entry
    adjustments: tuple[Entry, ...]
    # 이름으로 보아 다른 줄을 더한 것 같은 줄.
    subtotals: tuple[Entry, ...] = ()
    unit: str = "KRW"
    is_tagged: bool = False


@dataclass(frozen=True, slots=True)
class LineItem:
    """손익계산서 항목 하나의 종전 금액, 조정, 새 금액."""

    scope: Scope
    period: Period | None
    label: str
    old: Entry
    adjustments: tuple[Entry, ...]
    new: Entry


@dataclass(frozen=True, slots=True)
class Unreadable:
    scope: Scope
    period: Period | None
    reason: str


def is_reconciliation(table: NoteTable) -> bool:
    """종전 금액과 새 금액이 함께 있는 표인지. 본문 금액의 내역으로 읽으면 안 된다."""
    return _is_profit_table(table) or _is_line_table(table)


# ── 영업손익 조정표 ───────────────────────────────────────


def profit_tables(
    report: XbrlReport, notes: FilingNotes | None, scope: Scope
) -> list[ProfitTable | Unreadable]:
    """XBRL에 태깅한 표가 있으면 그것만 읽고, 없으면 공시 본문의 표를 읽는다."""
    if tagged := list(_tagged_tables(report, scope)):
        return tagged
    return [
        found
        for table in (notes.tables if notes else ())
        if notes and table.scope is scope and _is_profit_table(table)
        for found in _printed_tables(table, notes.file, scope, report.metadata.period)
    ]


def _tagged_tables(report: XbrlReport, scope: Scope) -> Iterator[ProfitTable | Unreadable]:
    own = (SCOPE_AXIS, SCOPE_MEMBERS[scope])
    # 기간 → 항목 → 구성요소 → 값.
    found: dict[tuple[Period, str], dict[str, dict[str, list[Fact]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list))
    )
    for fact in report.facts:
        members = dict(fact.context.dimensions)
        if own in fact.context.dimensions and COMPONENTS_AXIS in members:
            # 다른 축이 더 붙은 금액은 같은 항목으로 더할 수 없다.
            concept = fact.concept if len(members) == 2 else ""
            found[fact.context.period, fact.unit][concept][members[COMPONENTS_AXIS]].append(fact)
    children = {
        parent: below
        for table in report.note_tables
        if table.scope is scope and COMPONENTS_AXIS in table.defaults
        for parent, below in table.children.items()
    }
    for (period, unit), concepts in sorted(found.items(), key=str):
        yield _tagged_table(report, scope, period, unit, concepts, children)


def _tagged_table(
    report: XbrlReport,
    scope: Scope,
    period: Period,
    unit: str,
    concepts: Mapping[str, Mapping[str, Sequence[Fact]]],
    children: Mapping[str, tuple[str, ...]],
) -> ProfitTable | Unreadable:
    if len(concepts) > 1:
        reason = "조정표의 금액이 여러 항목에 나뉘어 있어 더할 금액을 정할 수 없음"
        return Unreadable(scope, period, reason)
    (facts,) = concepts.values()
    try:
        amounts = {m: a for m, same in facts.items() if (a := amount_of(same)) is not None}
    except Unusable as problem:
        return Unreadable(scope, period, str(problem))
    if not {NEW_MEMBER, OLD_MEMBER} <= amounts.keys():
        return Unreadable(scope, period, "조정표에 두 영업손익이 함께 있지 않음")
    adjustments = [
        _tagged_entry(report, member, amount)
        for member, amount in amounts.items()
        # 아래 구성요소가 함께 실린 구성요소는 그 합계다.
        if member not in (NEW_MEMBER, OLD_MEMBER) and not _has_below(member, children, amounts)
    ]
    new, old = (_tagged_entry(report, m, amounts[m]) for m in (NEW_MEMBER, OLD_MEMBER))
    return ProfitTable(scope, period, new, old, tuple(adjustments), unit=unit, is_tagged=True)


def _has_below(
    member: str, children: Mapping[str, tuple[str, ...]], amounts: Mapping[str, Amount]
) -> bool:
    """금액이 실린 구성요소가 아래에 있는지. 중간 단계에는 금액이 없을 수 있다."""
    seen, waiting = {member}, list(children.get(member, ()))
    while waiting:
        child = waiting.pop()
        if child in amounts and child != member:
            return True
        if child not in seen:
            seen.add(child)
            waiting += children.get(child, ())
    return False


def _tagged_entry(report: XbrlReport, member: str, amount: Amount) -> Entry:
    fact = amount.fact
    return Entry(report.label(member), amount.value, amount.interval, fact.location, fact.concept)


def _is_profit_table(table: NoteTable) -> bool:
    kinds = {_profit_kind(row.labels) for row in table.rows}
    return {"new", "old"} <= kinds


def _profit_kind(labels: Sequence[str]) -> str:
    names = [_NUMBERING.sub("", "".join(text.split())) for text in labels]
    if any(_OLD_PROFIT.fullmatch(name) for name in names):
        return "old"
    return "new" if any(_NEW_PROFIT.fullmatch(name) for name in names) else ""


def _printed_tables(
    table: NoteTable, file: str, scope: Scope, period: Period | None
) -> Iterator[ProfitTable | Unreadable]:
    kinds = [_profit_kind(row.labels) for row in table.rows]
    if kinds.count("new") > 1 or kinds.count("old") > 1:
        reason = "두 영업손익의 줄이 둘 이상이라 어느 것인지 정할 수 없음"
        yield Unreadable(scope, None, reason)
        return
    ends = kinds.index("new"), kinds.index("old")
    between = range(min(ends) + 1, max(ends))
    for x, names in enumerate(table.columns):
        new, old = (table.rows[y].cells[x] for y in ends)
        if not (_DIGIT.search(new.text) or _DIGIT.search(old.text)):
            # 주석 번호나 참조를 적은 열.
            continue
        when = _column_period(names, table.captions, period)
        if new.value is None or old.value is None:
            yield Unreadable(scope, when, "두 영업손익 가운데 하나를 읽을 수 없음")
            continue
        rows = [y for y in between if not _is_empty(table.rows[y].cells[x], table.rows[y].labels)]
        broken = [y for y in rows if table.rows[y].cells[x].value is None]
        if broken:
            name = _row_name(table.rows[broken[0]].labels)
            yield Unreadable(scope, when, f"금액을 읽을 수 없는 줄이 있음: {name}")
            continue
        entries = {y: _printed_entry(table, file, y, x) for y in (*ends, *rows)}
        sums = {y for y in rows if _is_subtotal(entries[y].label)}
        yield ProfitTable(
            scope,
            when,
            entries[ends[0]],
            entries[ends[1]],
            tuple(entries[y] for y in rows if y not in sums),
            tuple(entries[y] for y in rows if y in sums),
        )


def _is_subtotal(label: str) -> bool:
    return bool(_SUBTOTAL.fullmatch(_IN_BRACKETS.sub("", "".join(label.split()))))


def _is_empty(cell: Cell, labels: Sequence[str]) -> bool:
    """빈칸이거나, 줄 전체를 병합한 제목이 되풀이된 칸."""
    return cell.value is None and (not cell.text.strip() or cell.text in labels)


def _row_name(labels: Sequence[str]) -> str:
    """가장 자세한 이름. 주석 번호만 적은 칸은 이름이 아니다."""
    named = [text for text in labels if re.search(r"[^\W\d_]", text)]
    return named[-1] if named else " ".join(labels)


def _printed_entry(table: NoteTable, file: str, y: int, x: int, label: str = "") -> Entry:
    row = table.rows[y]
    # 빈칸은 금액이 없다는 뜻이라 0으로 둔다.
    value = row.cells[x].value or Decimal(0)
    return Entry(
        label or _row_name(row.labels),
        value,
        Interval.of(value, table.precision),
        SourceLocation(file, row.line, ""),
    )


# ── 항목별 조정표 ─────────────────────────────────────────


def line_items(
    report: XbrlReport, notes: FilingNotes | None, scope: Scope
) -> list[LineItem | Unreadable]:
    """XBRL에 이 표를 위한 항목은 찾지 못해 공시 본문의 표만 읽는다."""
    return [
        found
        for table in (notes.tables if notes else ())
        if notes and table.scope is scope and _is_line_table(table)
        for found in _line_items(table, notes.file, scope, report.metadata.period)
    ]


def _column_kind(names: Sequence[str]) -> str:
    """머리글이 여러 줄이면 아래 줄일수록 그 열만의 이름이다."""
    for name in reversed(names):
        text = "".join(name.split())
        # "제1118호 적용에 따른 차이 조정"처럼 기준서 이름이 함께 있을 수 있어 조정을 먼저 본다.
        for kind, pattern in (
            ("text", _TEXT_COLUMN),
            ("old", _BEFORE_COLUMN),
            ("new", _AFTER_COLUMN),
            ("adjustment", _ADJUSTMENT_COLUMN),
            ("new", _NEW_COLUMN),
            ("old", _OLD_COLUMN),
        ):
            if pattern.search(text):
                return kind
    return "unknown"


def _is_line_table(table: NoteTable) -> bool:
    kinds = {_column_kind(names) for names in table.columns}
    # 회계정책을 바꾸어 다시 작성한 표도 조정 전과 조정 후를 적는다.
    titles = "".join("".join([*table.captions, *(n for c in table.columns for n in c)]).split())
    return {"old", "adjustment", "new"} <= kinds and bool(_STANDARD_NAME.search(titles))


def _line_items(
    table: NoteTable, file: str, scope: Scope, period: Period | None
) -> Iterator[LineItem | Unreadable]:
    kinds = [_column_kind(names) for names in table.columns]
    amounts = [
        x
        for x, kind in enumerate(kinds)
        # 무엇인지 모르는 열은 금액이 있을 때만 문제가 된다.
        if kind in _COLUMN_CODES or (kind != "text" and any(r.cells[x].value for r in table.rows))
    ]
    pattern = "".join(_COLUMN_CODES.get(kinds[x], "?") for x in amounts)
    if not re.fullmatch(r"(?:oa+n)+|(?:na+o)+", pattern):
        reason = "종전 금액, 조정, 새 금액의 열을 차례대로 찾지 못함"
        yield Unreadable(scope, None, reason)
        return
    for match in re.finditer(r"oa+n|na+o", pattern):
        columns = amounts[match.start() : match.end()]
        names = [name for x in columns for name in table.columns[x]]
        when = _column_period(names, table.captions, period)
        for y, row in enumerate(table.rows):
            cells = [row.cells[x] for x in columns]
            if any(cell.value is None and _DIGIT.search(cell.text) for cell in cells):
                yield Unreadable(scope, when, "금액을 읽을 수 없는 칸이 있음")
                continue
            # "해당 없음"처럼 글로 적은 줄은 비교할 금액이 없다.
            if any(cell.value is None and cell.text.strip() for cell in cells):
                continue
            if not any(cell.value for cell in cells):
                continue
            label = _line_name(table, y)
            old, *adjustments, new = (
                _printed_entry(table, file, y, x, f"{label} ({table.columns[x][-1]})")
                for x in (columns if kinds[columns[0]] == "old" else reversed(columns))
            )
            yield LineItem(scope, when, label, old, tuple(adjustments), new)


def _line_name(table: NoteTable, y: int) -> str:
    """종전 기준에 없던 항목은 왼쪽이 비어 있고 오른쪽에 이름이 있다."""
    row = table.rows[y]
    right = [
        cell.text
        for names, cell in zip(table.columns, row.cells, strict=True)
        if _column_kind(names) == "text" and cell.value is None
    ]
    return next((t for t in (*row.labels, *right) if re.search(r"[^\W\d_]", t)), "이름 없는 줄")


# ── 기간 ──────────────────────────────────────────────────


def _column_period(
    names: Sequence[str], captions: Sequence[str], period: Period | None
) -> Period | None:
    """머리글의 `당반기 3개월`, `전기` 같은 말로 정한 기간. 확실하지 않으면 None."""
    if period is None or period.start is None:
        return None
    texts = ["".join(name.split()) for name in names]
    read = {p for text in texts if (p := read_period(_SPAN.sub("", text), period.end))}
    if not read:
        read = {p for text in captions if (p := read_caption_period(text))}
    span = _span(period.start, period.end, "".join(texts))
    # 손익은 기간의 금액이라 `당기초`라고 적힌 열은 무엇인지 알 수 없다.
    if span is None or len(read) != 1 or (when := read.pop()).opening:
        return None
    return _years_before(span, when)


def _span(start: date, end: date, text: str) -> Period | None:
    days = (end - start).days + 1
    quarter, cumulative = "3개월" in text, "누적" in text
    if days <= _ONE_QUARTER or cumulative or (days >= _SHORTEST_YEAR and not quarter):
        return Period(end, start)
    if not quarter or days >= _SHORTEST_YEAR:
        return None
    months = end.year * 12 + end.month - 3
    return Period(end, date(months // 12, months % 12 + 1, 1))


def _years_before(period: Period, when: NotePeriod) -> Period:
    return Period(
        _same_day(period.end, when.years_ago),
        _same_day(period.start, when.years_ago) if period.start else None,
    )


def _same_day(day: date, years_ago: int) -> date:
    """몇 해 전의 같은 날. 월말은 그 해의 월말이다."""
    year = day.year - years_ago
    last = monthrange(year, day.month)[1]
    is_month_end = day.day == monthrange(day.year, day.month)[1]
    return date(year, day.month, last if is_month_end else day.day)
