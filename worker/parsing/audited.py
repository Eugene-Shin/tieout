"""첨부된 감사보고서의 재무제표를 읽는다. 외부감사인이 감사한 금액이고 XBRL과 따로 작성된다.

칸에 항목 이름이 붙어 있지 않아 행의 이름과 금액만 담는다. 자본변동표는 열의 구성이 회사마다 달라
읽지 않는다. 당기와 전기 열을 확실히 가릴 수 없으면 읽지 않고 이유를 problems에 남긴다.
"""

import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from lxml import etree

from worker.parsing.body import Statement, TableKey
from worker.parsing.document import (
    CELL_TAGS,
    Cell,
    DocumentFormatError,
    cell_text,
    read_audit_reports,
    read_cell,
)
from worker.parsing.model import Precision, Scope
from worker.parsing.table import HAS_AMOUNT, GridRow, parse_fragment, read_unit, split_header

# 비교하는 기간은 당기와 전기뿐이다. 감사보고서에는 그 앞의 기간이 실리지 않는다.
YEARS = 2

_TITLE = re.compile(r"<TITLE[^>]*>(.*?)</TITLE>", re.DOTALL)
_ATTACHED = re.compile(r"\(첨부\)(?:연결)?재무제표")
_BLOCK = re.compile(r"<TITLE[ >].*?</TITLE>|<TABLE[ >].*?</TABLE>|<P[ >].*?</P>", re.DOTALL)
_KIND = re.compile(r"재무상태표|손익계산서|자본변동표|현금흐름표")
# 이보다 길면 표 제목이 아니라 재무제표를 언급한 문장이다.
_LONGEST_TITLE = 40

_CURRENT = re.compile(r"\(당\)|당기")
_PRIOR = re.compile(r"\(전\)|전기")
_TERM = re.compile(r"제(\d+)")
_NOT_COMPARED = re.compile(r"기초|[당전]\)?기?초|감사받지|검토받지")
# `지배주주당기순이익`과 `소유주당기순이익`은 주주의 당기순이익이라 주당이익이 아니다.
_PER_SHARE = re.compile(r"주당(?!기)|(?<!지배주)(?<!기업주)(?<!회사주)(?<!소유)주당기")


@dataclass(frozen=True, slots=True)
class AuditedRow:
    label: str
    # 당기, 전기 순서. None은 감사받지 않았거나 없는 열이고, text가 비면 금액을 적지 않은 칸이다.
    cells: tuple[Cell | None, ...]
    precision: Precision
    line: int


@dataclass(frozen=True, slots=True)
class AuditedStatements:
    files: dict[Scope, str]
    rows: dict[TableKey, tuple[AuditedRow, ...]]
    problems: dict[Scope, tuple[str, ...]]


def load_audited(*paths: Path) -> AuditedStatements:
    """공시 원본이나 공시 전 감사보고서의 압축 파일에서 감사보고서의 재무제표를 읽는다."""
    reports = read_audit_reports(*paths)
    rows: dict[TableKey, list[AuditedRow]] = defaultdict(list)
    problems: dict[Scope, list[str]] = defaultdict(list)
    for scope, (_, text) in reports.items():
        unreadable: set[Statement] = set()
        for statement, found in _read_report(text):
            if isinstance(found, str):
                problems[scope].append(f"{statement}: {found}" if statement else found)
                if statement:
                    unreadable.add(statement)
            elif statement:
                rows[statement, scope].extend(found)
        # 나뉜 표의 일부만 읽으면 행의 순서가 어긋나므로 함께 버린다.
        for statement in unreadable:
            rows.pop((statement, scope), None)
    return AuditedStatements(
        files={scope: name for scope, (name, _) in reports.items()},
        rows={key: tuple(found) for key, found in rows.items()},
        problems={scope: tuple(found) for scope, found in problems.items()},
    )


type _Found = tuple[Statement | None, list[AuditedRow] | str]


def _read_report(text: str) -> list[_Found]:
    bounds = _attached(text)
    if bounds is None:
        return [(None, "첨부된 재무제표를 찾지 못함")]
    found: list[_Found] = []
    statement: Statement | None = None
    captions: list[str] = []
    for block in _BLOCK.finditer(text, *bounds):
        try:
            element = parse_fragment(block[0])
        except etree.XMLSyntaxError:
            found.append((statement, "표의 XML 형식이 깨져 있음"))
            continue
        is_table = element.tag == "TABLE"
        cells = list(element.iter(*CELL_TAGS)) if is_table else [element]
        texts = [cell_text(cell) for cell in cells]
        if not any(HAS_AMOUNT.fullmatch("".join(cell.split())) for cell in texts):
            captions += texts
            statement = _kind(texts) or statement
            continue
        if statement is not None and statement is not Statement.CHANGES_IN_EQUITY:
            line = text.count("\n", 0, block.start())
            try:
                found.append((statement, _read_table(element, captions, line)))
            except ValueError as problem:
                found.append((statement, str(problem)))
        captions = []
    return found


def _attached(text: str) -> tuple[int, int] | None:
    """`(첨부)재무제표` 제목부터 `주석` 제목까지."""
    start = None
    for title in _TITLE.finditer(text):
        name = "".join(re.sub(r"<[^>]+>", "", title[1]).split())
        if _ATTACHED.fullmatch(name):
            start = title.end()
        elif start is not None and name == "주석":
            return start, title.start()
    return None


def _kind(texts: list[str]) -> Statement | None:
    for text in reversed(texts):
        compact = "".join(text.split())
        if len(compact) <= _LONGEST_TITLE and (match := _KIND.search(compact)):
            return Statement(match[0])
    return None


def _read_table(table: etree._Element, captions: list[str], lines_before: int) -> list[AuditedRow]:
    precision = read_unit(captions)
    header, body = split_header(table)
    years = _years(header)
    rows: list[AuditedRow] = []
    for line, slots in body:
        label = slots[0][0]
        if all(text in ("", label) for text, _ in slots[1:]):
            # 금액 없이 이름만 있는 줄. 이름 칸을 금액 열까지 병합한 표가 있다.
            continue
        # 주당이익은 표의 단위와 관계없이 원으로 적는다.
        unit = Precision(0) if _PER_SHARE.search(label) else precision
        cells = tuple(
            _read_year([slots[x][0] for x in columns], unit) if columns else None
            for columns in years
        )
        rows.append(AuditedRow(label, cells, unit, lines_before + line))
    return rows


def _years(header: list[GridRow]) -> list[list[int]]:
    """당기와 전기의 열 번호. 한 기간이 세부 금액 열과 합계 열로 나뉜 표가 많다."""
    width = len(header[0][1]) if header else 0
    names = ["".join("".join(row[x][0] for _, row in header).split()) for x in range(width)]
    terms = [int(match[1]) for name in names if (match := _TERM.search(name))]
    years: list[list[int]] = [[] for _ in range(YEARS)]
    for x, name in enumerate(names):
        year = _year_of(name, max(terms, default=0))
        if year is not None and not _NOT_COMPARED.search(name):
            years[year].append(x)
    # 같은 기간에 `3개월`과 `누적`처럼 이름이 다른 열이 있으면 어느 금액인지 알 수 없다.
    if not years[0] or any(len({names[x] for x in columns}) > 1 for columns in years):
        raise DocumentFormatError("당기와 전기 열을 알 수 없음")
    return years


def _year_of(name: str, latest: int) -> int | None:
    if _CURRENT.search(name):
        return 0
    if _PRIOR.search(name):
        return 1
    term = _TERM.search(name)
    if term is None or latest - int(term[1]) >= YEARS:
        return None
    return latest - int(term[1])


def _read_year(texts: list[str], unit: Precision) -> Cell:
    written = list(dict.fromkeys(text for text in map(_compact, texts) if text))
    if len(written) > 1 and "-" in written:
        written.remove("-")
    if len(written) > 1:
        # 세부 금액 열과 합계 열에 모두 적힌 칸은 어느 쪽이 이 행의 금액인지 알 수 없다.
        return Cell(" / ".join(written), None)
    return read_cell(written[0], unit) if written else Cell("", None)


def _compact(text: str) -> str:
    return re.sub(r"^\(-\)(?=\d)", "-", "".join(text.split())).removesuffix("원")
