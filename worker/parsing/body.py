"""공시 원본(document.xml)에서 재무제표 본문 표를 읽는다. 사람이 읽는 항목 이름과 금액을 담는다.

DART는 재무제표 표를 `{XBRL}BS_C`처럼 이름이 붙은 묶음으로 나눈다. 앞 두 글자가 재무제표,
마지막 글자가 연결(C)·별도(S)다. 문서의 다른 부분은 XML 형식이 깨져 있을 수 있어 묶음만 읽는다.
표를 확실히 읽지 못하면 추측하지 않고 이유를 problems에 남긴다.
"""

import re
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path

from lxml import etree

from worker.parsing.document import (
    CELL_TAGS,
    UNIT_EXPONENT,
    UNMARKED_SCOPE,
    Cell,
    DocumentFormatError,
    cell_text,
    read_cell,
    read_document,
    span,
    statement_groups,
)
from worker.parsing.model import Precision, Scope

_UNIT = re.compile(r"\(\s*단위\s*:\s*([^)]*?)\s*\)")
_AS_OF = re.compile(r"(.*\S)\s+(\d{4})\.(\d{2})\.(\d{2}) 현재")


class Statement(StrEnum):
    FINANCIAL_POSITION = "재무상태표"
    CHANGES_IN_EQUITY = "자본변동표"
    PROFIT_OR_LOSS = "손익계산서"
    CASH_FLOWS = "현금흐름표"


_STATEMENTS = {"BS": Statement.FINANCIAL_POSITION, "EF": Statement.CHANGES_IN_EQUITY}

type TableKey = tuple[Statement, Scope]


@dataclass(frozen=True, slots=True)
class BodyRow:
    label: str
    cells: tuple[Cell, ...]
    line: int


@dataclass(frozen=True, slots=True)
class BodyTable:
    columns: tuple[str, ...]
    # 재무상태표 열의 기준일. 자본변동표는 행에 날짜가 있어 모두 None이다.
    column_dates: tuple[date | None, ...]
    rows: tuple[BodyRow, ...]
    precision: Precision


@dataclass(frozen=True, slots=True)
class FilingBody:
    file: str
    tables: dict[TableKey, BodyTable]
    problems: dict[TableKey, str]


def load_body(path: Path) -> FilingBody:
    """OpenDART `document`로 받은 압축 파일에서 연결·별도 재무상태표와 자본변동표를 읽는다."""
    file, text = read_document(path)
    tables: dict[TableKey, BodyTable] = {}
    problems: dict[TableKey, str] = {}
    for group in statement_groups(text):
        if group.code not in _STATEMENTS:
            continue
        statement = _STATEMENTS[group.code]
        if group.scope is None:
            problems |= {(statement, scope): UNMARKED_SCOPE for scope in Scope}
            continue
        key = (statement, group.scope)
        if key in tables or key in problems:
            problems.setdefault(key, "같은 재무제표가 여러 번 나옴")
            continue
        try:
            tables[key] = _read_group(group.source, statement, group.lines_before)
        except ValueError as problem:
            problems[key] = str(problem)
    readable = {key: table for key, table in tables.items() if key not in problems}
    return FilingBody(file, readable, problems)


def _read_group(source: str, statement: Statement, lines_before: int) -> BodyTable:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        group = etree.fromstring(source, parser)
    except etree.XMLSyntaxError:
        raise DocumentFormatError("표의 XML 형식이 깨져 있음") from None
    grids = [table for table in group.iter("TABLE") if table.find("THEAD") is not None]
    if len(grids) != 1:
        raise DocumentFormatError(f"머리글이 있는 표가 {len(grids)}개임")
    title = [
        cell_text(cell) for cell in group.iter(*CELL_TAGS) if grids[0] not in cell.iterancestors()
    ]
    precision = _precision(title)
    columns = read_columns(grids[0])
    dates: tuple[date | None, ...] = (None,) * len(columns)
    if statement is Statement.FINANCIAL_POSITION:
        dates = _column_dates(title, columns)

    rows: list[BodyRow] = []
    for row in grids[0].iterfind("TBODY/TR"):
        label, *cells = [cell_text(cell) for cell in row.iterchildren(*CELL_TAGS)] or [""]
        if len(cells) != len(columns):
            raise DocumentFormatError(f"'{label}' 행의 칸 수가 머리글과 다름")
        line = lines_before + _line(row)
        rows.append(BodyRow(label, tuple(read_cell(text, precision) for text in cells), line))
    return BodyTable(columns, dates, tuple(rows), precision)


def _precision(title: list[str]) -> Precision:
    units = {match[1] for line in title for match in _UNIT.finditer(line)}
    if len(units) != 1 or not units <= UNIT_EXPONENT.keys():
        raise DocumentFormatError(
            f"금액 단위를 알 수 없음: {', '.join(sorted(units)) or '표시 없음'}"
        )
    return Precision(-UNIT_EXPONENT[units.pop()])


def read_columns(table: etree._Element) -> tuple[str, ...]:
    """머리글의 병합된 칸을 펼쳐 각 열의 맨 아래 이름을 돌려준다. 첫 열은 행 이름이라 뺀다."""
    header = table.findall("THEAD/TR")
    grid: dict[tuple[int, int], str] = {}
    for y, row in enumerate(header):
        x = 0
        for cell in row.iterchildren(*CELL_TAGS):
            while (y, x) in grid:
                x += 1
            for dy in range(span(cell, "ROWSPAN")):
                for dx in range(span(cell, "COLSPAN")):
                    grid[(y + dy, x + dx)] = cell_text(cell)
    width = max((x for _, x in grid), default=-1) + 1
    if len(grid) != width * len(header) or any(y >= len(header) for y, _ in grid):
        raise DocumentFormatError("머리글의 병합된 칸이 맞지 않음")
    return tuple(grid[(len(header) - 1, x)] for x in range(1, width))


def _column_dates(title: list[str], columns: tuple[str, ...]) -> tuple[date, ...]:
    dates = {
        match[1]: date(int(match[2]), int(match[3]), int(match[4]))
        for line in title
        if (match := _AS_OF.fullmatch(line))
    }
    if missing := [column for column in columns if column not in dates]:
        raise DocumentFormatError(f"열의 기준일을 알 수 없음: {', '.join(missing)}")
    return tuple(dates[column] for column in columns)


def _line(element: etree._Element) -> int:
    line = element.sourceline
    return line if isinstance(line, int) else 1
