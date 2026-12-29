"""공시 원본의 자유 형식 표를 읽는 공용 함수. 병합된 칸을 펼치고 머리글과 단위를 가린다."""

import re

from lxml import etree

from worker.parsing.document import CELL_TAGS, UNIT_EXPONENT, DocumentFormatError, cell_text, span
from worker.parsing.model import Precision

# 본문에 `<당기말>`이나 `A & B`를 그대로 적은 공시가 많다. DART 태그는 모두 영문 대문자다.
_STRAY_LESS_THAN = re.compile(r"<(?!/?[A-Z][A-Z0-9-]*[\s/>])")
_STRAY_AMPERSAND = re.compile(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9A-Fa-f]+);)")

UNIT = re.compile(r"단위\s*[:：]?\s*([^)\]>]*)")
# `천 원`처럼 띄어 쓴 단위. 붙이지 않으면 원으로 읽힌다.
_SPACED_WON = re.compile(r"(천|백만)\s+원")
# `지배주주당기순이익`과 `소유주당기순이익`은 주주의 당기순이익이라 주당이익이 아니다.
PER_SHARE = re.compile(r"주당(?!기)|(?<!지배주)(?<!기업주)(?<!회사주)(?<!소유)주당기")
HAS_AMOUNT = re.compile(r"\(?[-△]?\d{1,3}(?:,\d{3})+\)?")

type Slot = tuple[str, bool]
type GridRow = tuple[int, tuple[Slot, ...]]


def parse_fragment(source: str) -> etree._Element:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    source = _STRAY_AMPERSAND.sub("&amp;", _STRAY_LESS_THAN.sub("&lt;", source))
    return etree.fromstring(source, parser)


def split_header(table: etree._Element) -> tuple[list[GridRow], list[GridRow]]:
    head = read_grid(table.findall("THEAD/TR"))
    body = read_grid(table.findall("TBODY/TR"))
    if head and body and len(head[0][1]) != len(body[0][1]):
        raise DocumentFormatError("머리글과 내용의 열 수가 다름")
    # THEAD 없이 머리글까지 TBODY에 적은 공시가 있다. 빈칸이 있는 줄은 머리글로 보지 않는다.
    while body and (not head or len(set(head[-1][1])) == 1) and _is_header(body[0]):
        head.append(body.pop(0))
        while body and _continues_header(head[-1], body[0]):
            head.append(body.pop(0))
    return head, body


def _is_header(row: GridRow) -> bool:
    texts = [text for text, _ in row[1]]
    return all(texts[1:]) and not any(HAS_AMOUNT.fullmatch(text) or text == "-" for text in texts)


def _continues_header(above: GridRow, row: GridRow) -> bool:
    """첫 칸이 위에서 병합되어 내려온 줄은 머리글의 둘째 줄이다."""
    return _is_header(row) and above[1][0] == row[1][0] and row[1][0][1]


def read_grid(rows: list[etree._Element]) -> list[GridRow]:
    """병합된 칸을 걸친 칸마다 되풀이해 채운다. 두 번째 값은 병합 여부다."""
    grid: dict[tuple[int, int], Slot] = {}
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
    return [
        (source_line(row), tuple(grid[(y, x)] for x in range(width))) for y, row in enumerate(rows)
    ]


def source_line(element: etree._Element) -> int:
    # lxml-stubs는 sourceline을 잘못 선언해 두어 실제 값으로 좁힌다.
    line: object = element.sourceline
    return line if isinstance(line, int) else 1


def written_units(captions: list[str]) -> set[str]:
    """표 앞에 적힌 단위. `(단위: 천 원, 주)`는 천원과 주다."""
    units: set[str] = set()
    for text in captions:
        for match in UNIT.finditer(text):
            units.update(re.split(r"[,/·\s]+", _SPACED_WON.sub(r"\1원", match[1])))
    return units - {""}


def read_unit(captions: list[str]) -> Precision:
    units = written_units(captions)
    amounts = units & UNIT_EXPONENT.keys()
    if len(amounts) != 1:
        raise DocumentFormatError(
            f"금액 단위를 알 수 없음: {', '.join(sorted(units)) or '표시 없음'}"
        )
    return Precision(-UNIT_EXPONENT[amounts.pop()])
