"""공시 원본(document.xml)의 주석 표를 읽는다. 상세 태깅이 없는 주석은 XBRL에 숫자가 없다.

주석은 회사가 자유롭게 쓴 글과 표라서 형식이 정해져 있지 않다. 표마다 단위, 머리글, 당기·전기를
확인하고, 하나라도 확실하지 않으면 그 표나 칸을 쓰지 않는다. 읽지 못한 표는 이유와 함께 남긴다.
"""

import re
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from lxml import etree

from worker.parsing.document import (
    CELL_TAGS,
    UNIT_EXPONENT,
    Cell,
    DocumentFormatError,
    cell_text,
    read_cell,
    read_document,
    span,
)
from worker.parsing.model import Precision, Scope

_TITLE = re.compile(r"<TITLE[^>]*>(.*?)</TITLE>", re.DOTALL)
_SECTION = re.compile(r"(?:\d+\.)?(연결)?재무제표주석")
_BLOCK = re.compile(r"<TABLE[ >].*?</TABLE>|<P[ >].*?</P>", re.DOTALL)
# 상세 태깅된 주석은 XBRL 값으로 만든 표라 묶음에 이름이 있다.
_TAGGED_NOTE = '<TABLE-GROUP ACLASS="{XBRL}NT_'
# 본문에 `<당기말>`이나 `A & B`를 그대로 적은 공시가 많다. DART 태그는 모두 영문 대문자다.
_STRAY_LESS_THAN = re.compile(r"<(?!/?[A-Z][A-Z0-9-]*[\s/>])")
_STRAY_AMPERSAND = re.compile(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9A-Fa-f]+);)")

# 재무상태표와 손익계산서. 금액 칸에 표준 항목 이름이, 첫 칸에 회사가 쓴 이름이 있다.
_STATEMENT = re.compile(
    r'<TABLE-GROUP ACLASS="\{XBRL\}(?:BS|IS|CIS)_([CS])\d*".*?</TABLE-GROUP>', re.DOTALL
)
_STATEMENT_ROW = re.compile(r"<TR[ >].*?</TR>", re.DOTALL)

_HEADING = re.compile(r"(\d{1,2})\s?\.\s*(?![\d.])(\S.*)")
# 문단 끝에 다음 주석의 제목이 붙은 경우.
_TRAILING_HEADING = re.compile(r".*(?:[^\d.]\.\s*|[^\d.]\s)(\d{1,2})\.\s*([가-힣][가-힣 ]{1,24})")
# 번호 하나를 건너뛴 공시까지 허용한다. 더 크면 본문 속 번호 목록일 수 있다.
_MAX_HEADING_STEP = 2

_UNIT = re.compile(r"단위\s*[:：]?\s*([^)\]>]*)")
_UNIT_MARK = re.compile(r"[(<\[]?\s*단위[^)\]>]*[)\]>]?")
_FOOTNOTE = re.compile(r"\(?\s*(?:주\s*\d|\*|※|주\))")
_HAS_AMOUNT = re.compile(r"\(?[-△]?\d{1,3}(?:,\d{3})+\)?")

_CURRENT, _PRIOR = r"(?:당|\(당\))", r"(?:전|\(전\))"
_PERIOD_WORD = (
    rf"(?:제?\d*(?P<before_prior>전전)|제?\d*(?P<current>{_CURRENT})|제?\d*(?P<prior>{_PRIOR}))"
    r"(?:분|반)?기?(?:말|(?P<opening>초))?"
)
_PERIOD = re.compile(rf"{_PERIOD_WORD}(?:현재)?")
_DATE = re.compile(r"(20\d\d)(?:년|[.\-/])(\d{1,2})(?:월|[.\-/])(\d{1,2})일?(?:현재)?")
# 문단 끝의 `① 당기말`, `(당기말)`, `<전기>`.
_YEAR = re.compile(r"(20\d\d)(?:년도?)?말?")
_CAPTION_PERIOD = re.compile(rf"(?:.*[.①-⑳(\[<:)\-]|\d+\))?({_PERIOD_WORD})[)\]>:]*", re.DOTALL)
# 기간만 적은 문단. 표의 내용을 설명하지 않는다.
_PERIOD_ONLY = re.compile(rf"[\W\d①-⑳]*{_PERIOD_WORD}\W*")


@dataclass(frozen=True, slots=True)
class NoteRow:
    # 왼쪽의 글자 칸. 병합된 칸은 걸친 행마다 되풀이한다.
    labels: tuple[str, ...]
    cells: tuple[Cell, ...]
    line: int


@dataclass(frozen=True, slots=True)
class NoteTable:
    scope: Scope
    number: int
    # 제목 뒤에 설명이 줄바꿈 없이 붙어 있는 공시가 있어 첫 문단 전체를 담는다.
    heading: str
    # 표 바로 앞의 문단과 작은 표에 적힌 글자.
    captions: tuple[str, ...]
    # 표의 내용을 설명하는 마지막 문단. 당기 표와 전기 표가 이어지면 둘이 같다.
    subject: str
    # 금액 열마다 머리글을 위에서 아래로.
    columns: tuple[tuple[str, ...], ...]
    rows: tuple[NoteRow, ...]
    precision: Precision
    line: int


@dataclass(frozen=True, slots=True)
class NoteProblem:
    scope: Scope
    number: int
    line: int
    reason: str


@dataclass(frozen=True, slots=True)
class PrintedItem:
    """공시 원본의 재무상태표나 손익계산서에 적힌 이름과 금액의 크기."""

    labels: frozenset[str]
    amounts: frozenset[Decimal]


@dataclass(frozen=True, slots=True)
class FilingNotes:
    file: str
    tables: tuple[NoteTable, ...]
    problems: tuple[NoteProblem, ...]
    # 재무제표 본문에 적힌 항목. 키의 두 번째 값은 표준 항목이다.
    printed: dict[tuple[Scope, str], PrintedItem]


@dataclass(slots=True)
class _Section:
    scope: Scope
    number: int = 0
    heading: str = ""
    captions: list[str] = field(default_factory=list)
    subject: str = ""
    # 표 뒤에 새 문단이 나오면 앞 표의 설명을 버린다.
    used: bool = False

    def close(self) -> None:
        # 설명 없이 이어지는 표는 단위만 물려받는다. 당기·전기는 달라질 수 있다.
        self.captions = [text for text in self.captions if _UNIT.search(text)]
        self.used = True

    def describe(self, texts: list[str]) -> None:
        if self.used:
            self.captions, self.used = [], False
        self.captions.extend(text for text in texts if text)
        for text in texts:
            described = _UNIT_MARK.sub("", text).strip()
            if described and not _PERIOD_ONLY.fullmatch("".join(described.split())):
                self.subject = described

    def enter(self, text: str) -> None:
        for pattern in (_HEADING, _TRAILING_HEADING):
            match = pattern.fullmatch(text)
            if match and 0 < int(match[1]) - self.number <= _MAX_HEADING_STEP:
                self.number, self.heading = int(match[1]), match[2]


def load_notes(path: Path) -> FilingNotes:
    """OpenDART `document`로 받은 압축 파일에서 연결·별도 주석의 금액 표를 모두 읽는다."""
    file, text = read_document(path)
    tables: list[NoteTable] = []
    problems: list[NoteProblem] = []
    for scope, start, end in _sections(text):
        for found in _read_section(text, _Section(scope), start, end):
            if isinstance(found, NoteTable):
                tables.append(found)
            else:
                problems.append(found)
    return FilingNotes(file, tuple(tables), tuple(problems), _printed_items(text))


def _printed_items(text: str) -> dict[tuple[Scope, str], PrintedItem]:
    labels: dict[tuple[Scope, str], set[str]] = defaultdict(set)
    amounts: dict[tuple[Scope, str], set[Decimal]] = defaultdict(set)
    for group in _STATEMENT.finditer(text):
        scope = Scope.CONSOLIDATED if group[1] == "C" else Scope.SEPARATE
        try:
            precision = _precision([group[0]])
        except DocumentFormatError:
            continue
        for source in _STATEMENT_ROW.findall(group[0]):
            try:
                cells = list(_parse(source).iterchildren(*CELL_TAGS))
            except etree.XMLSyntaxError:
                continue
            for cell in cells[1:]:
                value = read_cell(cell_text(cell), precision).value
                if (concept := cell.get("ACODE")) and value is not None:
                    labels[scope, concept].add(cell_text(cells[0]))
                    amounts[scope, concept].add(abs(value))
    return {key: PrintedItem(frozenset(labels[key]), frozenset(amounts[key])) for key in labels}


def _sections(text: str) -> Iterator[tuple[Scope, int, int]]:
    titles = list(_TITLE.finditer(text))
    ends = [title.start() for title in titles[1:]] + [len(text)]
    for title, end in zip(titles, ends, strict=True):
        name = "".join(re.sub(r"<[^>]+>", "", title[1]).split())
        if match := _SECTION.fullmatch(name):
            yield Scope.CONSOLIDATED if match[1] else Scope.SEPARATE, title.end(), end


def _read_section(
    text: str, section: _Section, start: int, end: int
) -> Iterator[NoteTable | NoteProblem]:
    first_line = text.count("\n", 0, start) + 1
    if text.find(_TAGGED_NOTE, start, end) >= 0:
        yield NoteProblem(section.scope, 0, first_line, "상세 태깅된 주석이라 XBRL 값을 써야 함")
        return
    line, position = first_line, start
    for block in _BLOCK.finditer(text, start, end):
        line += text.count("\n", position, block.start())
        position = block.start()
        try:
            element = _parse(block[0])
        except etree.XMLSyntaxError:
            section.close()
            yield NoteProblem(section.scope, section.number, line, "표의 XML 형식이 깨져 있음")
            continue
        if element.tag == "P":
            paragraph = cell_text(element)
            section.enter(paragraph)
            section.describe([paragraph])
            continue
        texts = [cell_text(cell) for cell in element.iter(*CELL_TAGS)]
        if not any(_HAS_AMOUNT.fullmatch(cell) for cell in texts):
            if not any(_FOOTNOTE.match(cell) for cell in texts):
                section.describe(texts)
            continue
        try:
            yield _read_table(element, section, line)
        except ValueError as problem:
            yield NoteProblem(section.scope, section.number, line, str(problem))
        section.close()


def _parse(source: str) -> etree._Element:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    source = _STRAY_AMPERSAND.sub("&amp;", _STRAY_LESS_THAN.sub("&lt;", source))
    return etree.fromstring(source, parser)


type _Slot = tuple[str, bool]


def _read_table(table: etree._Element, section: _Section, line: int) -> NoteTable:
    header, body = _split_header(table)
    captions = [*section.captions]
    if header and len(set(header[0][1])) == 1:
        # `(단위: 원)`만 적은 첫 줄. 모든 칸이 하나로 병합되어 있다.
        captions.append(header[0][1][0][0])
        header = header[1:]
    if not header:
        raise DocumentFormatError("머리글을 찾을 수 없음")
    precision = _precision(captions)
    width = len(header[0][1])
    first = _first_amount_column(body, width)
    rows = tuple(
        NoteRow(
            labels=tuple(text for text, _ in cells[:first]),
            # 병합된 칸의 금액은 어느 칸의 것인지 알 수 없어 금액으로 읽지 않는다.
            cells=tuple(
                Cell(text, None) if merged else read_cell(text, precision)
                for text, merged in cells[first:]
            ),
            line=line + row_line - 1,
        )
        for row_line, cells in body
    )
    columns = tuple(
        tuple(dict.fromkeys(cells[x][0] for _, cells in header)) for x in range(first, width)
    )
    return NoteTable(
        section.scope,
        section.number,
        section.heading,
        tuple(captions),
        section.subject,
        columns,
        rows,
        precision,
        line,
    )


type _GridRow = tuple[int, tuple[_Slot, ...]]


def _split_header(table: etree._Element) -> tuple[list[_GridRow], list[_GridRow]]:
    head = _grid(table.findall("THEAD/TR"))
    body = _grid(table.findall("TBODY/TR"))
    if head and body and len(head[0][1]) != len(body[0][1]):
        raise DocumentFormatError("머리글과 내용의 열 수가 다름")
    # THEAD 없이 머리글까지 TBODY에 적은 공시가 있다. 빈칸이 있는 줄은 머리글로 보지 않는다.
    while body and (not head or len(set(head[-1][1])) == 1) and _is_header(body[0]):
        head.append(body.pop(0))
        while body and _continues_header(head[-1], body[0]):
            head.append(body.pop(0))
    return head, body


def _is_header(row: _GridRow) -> bool:
    texts = [text for text, _ in row[1]]
    return all(texts[1:]) and not any(_HAS_AMOUNT.fullmatch(text) or text == "-" for text in texts)


def _continues_header(above: _GridRow, row: _GridRow) -> bool:
    """첫 칸이 위에서 병합되어 내려온 줄은 머리글의 둘째 줄이다."""
    return _is_header(row) and above[1][0] == row[1][0] and row[1][0][1]


def _grid(rows: list[etree._Element]) -> list[_GridRow]:
    """병합된 칸을 걸친 칸마다 되풀이해 채운다. 두 번째 값은 병합 여부다."""
    grid: dict[tuple[int, int], _Slot] = {}
    for y, row in enumerate(rows):
        x = 0
        for cell in row.iterchildren(*CELL_TAGS):
            while (y, x) in grid:
                x += 1
            height, width = span(cell, "ROWSPAN"), span(cell, "COLSPAN")
            slot = (cell_text(cell), height * width > 1)
            for dy in range(height):
                for dx in range(width):
                    if grid.setdefault((y + dy, x + dx), slot) is not slot:
                        raise DocumentFormatError("병합된 칸이 서로 겹침")
    width = max((x for _, x in grid), default=-1) + 1
    if len(grid) != width * len(rows) or any(y >= len(rows) for y, _ in grid):
        raise DocumentFormatError("행마다 칸 수가 다름")
    return [(_line(row), tuple(grid[(y, x)] for x in range(width))) for y, row in enumerate(rows)]


def _line(element: etree._Element) -> int:
    # lxml-stubs는 sourceline을 잘못 선언해 두어 실제 값으로 좁힌다.
    line: object = element.sourceline
    return line if isinstance(line, int) else 1


def _first_amount_column(body: list[_GridRow], width: int) -> int:
    for x in range(1, width):
        if any(_HAS_AMOUNT.fullmatch(cells[x][0]) for _, cells in body):
            return x
    raise DocumentFormatError("금액 열을 찾을 수 없음")


def _precision(captions: list[str]) -> Precision:
    units: set[str] = set()
    for text in captions:
        for match in _UNIT.finditer(text):
            units.update(re.split(r"[,/·\s]+", match[1]))
    amounts = units & UNIT_EXPONENT.keys()
    if len(amounts) != 1:
        raise DocumentFormatError(
            f"금액 단위를 알 수 없음: {', '.join(sorted(units - {''})) or '표시 없음'}"
        )
    return Precision(-UNIT_EXPONENT[amounts.pop()])


@dataclass(frozen=True, slots=True)
class NotePeriod:
    """당기가 0, 전기가 1. opening은 그 기간의 처음(당기초 = 전기말)."""

    years_ago: int
    opening: bool = False


def read_period(text: str, fiscal_end: date) -> NotePeriod | None:
    """칸 하나가 기간만 나타낼 때 읽는다. `당기말`, `제 26(당) 기`, `2025.12.31`."""
    compact = "".join(text.split())
    if match := _DATE.fullmatch(compact):
        same_day = (int(match[2]), int(match[3])) == (fiscal_end.month, fiscal_end.day)
        years = fiscal_end.year - int(match[1])
        return NotePeriod(years) if same_day and years >= 0 else None
    if match := _YEAR.fullmatch(compact):
        years = fiscal_end.year - int(match[1])
        return NotePeriod(years) if years >= 0 else None
    match = _PERIOD.fullmatch(compact)
    return _period_of(match) if match else None


def read_caption_period(text: str) -> NotePeriod | None:
    """`(당기말)`, `다음과 같습니다.① 전기`처럼 문단 끝에 적힌 기간을 읽는다."""
    match = _CAPTION_PERIOD.fullmatch("".join(text.split()))
    return _period_of(match) if match else None


def _period_of(match: re.Match[str]) -> NotePeriod:
    years = 2 if match["before_prior"] else 1 if match["prior"] else 0
    return NotePeriod(years, match["opening"] is not None)
