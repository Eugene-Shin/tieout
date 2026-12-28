"""공시 원본(document.xml)의 재무제표에서 금액 칸마다 붙은 XBRL 항목 이름을 함께 읽는다.

DART는 금액 칸에 표준 항목 이름(ACODE)과 XBRL 컨텍스트 이름(ACONTEXT)을 적어 둔다. 그래서 칸과
XBRL 값을 이름 추측 없이 이을 수 있다. 컨텍스트 이름이 없는 공시는 열의 기간으로 대신 찾는다.
2023 사업연도까지는 항목 이름이 없는 공시가 많다. 그런 줄은 이름을 비워 두고 금액만 읽는다.
"""

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from lxml import etree

from worker.parsing.body import Statement, TableKey, read_columns
from worker.parsing.document import (
    CELL_TAGS,
    UNMARKED_SCOPE,
    DocumentFormatError,
    cell_text,
    read_cell,
    read_document,
    statement_groups,
)
from worker.parsing.model import Period, Precision, Scope
from worker.parsing.table import parse_fragment, read_unit, source_line

_STATEMENTS = {
    "BS": Statement.FINANCIAL_POSITION,
    "IS": Statement.PROFIT_OR_LOSS,
    "CIS": Statement.PROFIT_OR_LOSS,
    "EF": Statement.CHANGES_IN_EQUITY,
    "CF": Statement.CASH_FLOWS,
}
_DATE = r"(\d{4})\.(\d{2})\.(\d{2})"
_TERM = re.compile(rf"(.*\S)\s+{_DATE}(?: 현재| 부터 {_DATE} 까지)")
# 표의 단위가 천원이어도 주당이익은 원으로 적고 이름에 단위를 붙인다.
_OWN_UNIT = re.compile(r"\(\s*단위\s*:\s*원\s*\)")


@dataclass(frozen=True, slots=True)
class PrintedCell:
    column: str
    context_id: str
    # 자본변동표의 열은 기간이 아니라 자본 구성요소라 None이다.
    period: Period | None
    # 재무제표에 실린 기간 가운데 몇 번째로 최근인지. 당기가 0이다.
    years_ago: int
    text: str
    # 원 단위 금액. text가 있는데 None이면 금액으로 읽지 못한 칸이다.
    value: Decimal | None
    precision: Precision
    # 차감 항목처럼 XBRL 값과 부호를 반대로 보여 주는 칸.
    negated: bool


@dataclass(frozen=True, slots=True)
class PrintedRow:
    label: str
    # 본문에 XBRL 항목 이름이 없으면 비어 있다.
    concept: str
    cells: tuple[PrintedCell, ...]
    line: int


@dataclass(frozen=True, slots=True)
class FilingStatements:
    file: str
    rows: dict[TableKey, tuple[PrintedRow, ...]]
    problems: dict[TableKey, str]


def load_statements(path: Path) -> FilingStatements:
    """OpenDART `document`로 받은 압축 파일에서 연결·별도 재무제표 네 가지를 읽는다."""
    file, text = read_document(path)
    rows: dict[TableKey, list[PrintedRow]] = defaultdict(list)
    problems: dict[TableKey, str] = {}
    for group in statement_groups(text):
        statement = _STATEMENTS[group.code]
        if group.scope is None:
            problems |= {(statement, scope): UNMARKED_SCOPE for scope in Scope}
            continue
        key = (statement, group.scope)
        try:
            rows[key].extend(_read_group(group.source, statement, group.lines_before))
        except etree.XMLSyntaxError:
            problems[key] = "표의 XML 형식이 깨져 있음"
        except ValueError as problem:
            problems[key] = str(problem)
    readable = {key: tuple(found) for key, found in rows.items() if key not in problems}
    return FilingStatements(file, readable, problems)


def _read_group(source: str, statement: Statement, lines_before: int) -> list[PrintedRow]:
    group = parse_fragment(source)
    grids = [table for table in group.iter("TABLE") if table.find("THEAD") is not None]
    if len(grids) != 1:
        raise DocumentFormatError(f"머리글이 있는 표가 {len(grids)}개임")
    title = [
        cell_text(cell) for cell in group.iter(*CELL_TAGS) if grids[0] not in cell.iterancestors()
    ]
    precision = read_unit(title)
    columns = read_columns(grids[0])
    periods = _periods(title, columns) if statement is not Statement.CHANGES_IN_EQUITY else {}
    order = sorted({period.end for period in periods.values()}, reverse=True)

    rows: list[PrintedRow] = []
    for row in grids[0].iterfind("TBODY/TR"):
        label, *cells = list(row.iterchildren(*CELL_TAGS))
        concept = next((code for cell in cells if (code := cell.get("ACODE"))), "")
        if not concept and not any(cell_text(cell) for cell in cells):
            continue
        name = cell_text(label)
        if len(cells) != len(columns):
            raise DocumentFormatError(f"'{name}' 행의 칸 수가 머리글과 다름")
        unit = Precision(0) if _OWN_UNIT.search(name) else precision
        printed = []
        for column, cell in zip(columns, cells, strict=True):
            read = read_cell(cell_text(cell), unit)
            period = periods.get(column)
            printed.append(
                PrintedCell(
                    column=column,
                    context_id=cell.get("ACONTEXT", ""),
                    period=period,
                    years_ago=order.index(period.end) if period else 0,
                    text=read.text,
                    value=read.value,
                    precision=unit,
                    negated=cell.get("ANEGATED") == "Y",
                )
            )
        rows.append(PrintedRow(name, concept, tuple(printed), lines_before + source_line(row)))
    return rows


def _periods(title: list[str], columns: tuple[str, ...]) -> dict[str, Period]:
    """표 제목의 `제 25 기 2025.01.01 부터 2025.12.31 까지`에서 열마다 기간을 찾는다."""
    periods: dict[str, Period] = {}
    for line in title:
        if match := _TERM.fullmatch(line):
            first, last = (_date(match.groups()[i : i + 3]) for i in (1, 4))
            if first is not None:
                periods[match[1]] = Period(last, first) if last else Period(first)
    if missing := [column for column in columns if column not in periods]:
        raise DocumentFormatError(f"열의 기간을 알 수 없음: {', '.join(missing)}")
    return periods


def _date(parts: tuple[str, ...]) -> date | None:
    return date(int(parts[0]), int(parts[1]), int(parts[2])) if parts[0] else None
