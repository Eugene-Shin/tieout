"""정정신고서(공시 본문 맨 앞의 <CORRECTION>)에서 고친 항목과 정정사유를 읽는다."""

import re
from dataclasses import dataclass

from lxml import etree

_HEADER_ITEM = "항목"
_HEADER_REASON = "정정사유"
_HEADER_BEFORE = "정정전"
_HEADER_AFTER = "정정후"
# 2023년 무렵부터 생긴 열. 금융당국의 정정요구·명령으로 고쳤는지를 적는다.
_HEADER_ORDERED = "정정요구"

_ORDERED_YES = frozenset({"예", "해당", "Y", "YES"})

# "3. 정정사유 : 기재오류" 처럼 표 밖에 사유를 한 번만 적는 양식.
_REASON_LINE = re.compile(
    r"정\s*정\s*(?:사\s*유|내\s*용)\s*[:：]\s*(.{2,300}?)\s*(?=\d\s*\.\s*정\s*정|$)"
)

# 재무상태표, 손익계산서, 포괄손익계산서, 현금흐름표, 자본변동표와 그 요약. 공백을 뺀 글자에 쓴다.
_STATEMENT = re.compile(
    r"재무제표(?!에?대?한?의?주석)|요약(?:연결|별도)?재무|재무정보|재무상태표|대차대조표(?!일)"
    r"|손익계산서|포괄손익|자본변동표|현금흐름표"
)


class NoticeFormatError(ValueError):
    """정정신고서를 읽을 수 없다."""


@dataclass(frozen=True, slots=True)
class CorrectionItem:
    item: str
    reason: str
    before: str
    after: str
    # 금융당국의 정정요구·명령으로 고쳤는지. 양식에 열이 없거나 비어 있으면 None.
    ordered: bool | None


@dataclass(frozen=True, slots=True)
class Notice:
    items: tuple[CorrectionItem, ...]
    # 표를 읽지 못한 양식에서도 사유를 확인할 수 있게 전체 글자를 남긴다.
    text: str

    @property
    def touches_statements(self) -> bool:
        """정정 항목이 재무제표 본문을 가리키는지. 표를 못 읽었으면 전체 글자로 본다."""
        if not self.items:
            return bool(_STATEMENT.search(_squeeze(self.text)))
        return any(_STATEMENT.search(_squeeze(f"{i.item}|{i.reason}")) for i in self.items)

    @property
    def reasons(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(item.reason for item in self.items if item.reason))


def decode_document(content: bytes) -> str:
    """옛 공시는 utf-8이라고 적고 실제로는 cp949인 경우가 많아 적힌 인코딩을 믿지 않는다."""
    for encoding in ("utf-8", "cp949"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise NoticeFormatError("정정신고서의 인코딩을 읽을 수 없다")


def read_notice(source: str) -> Notice:
    start, end = source.find("<CORRECTION"), source.find("</CORRECTION>")
    if start < 0 or end < 0:
        raise NoticeFormatError("정정신고서가 없다")
    # `&cr;`은 DART가 쓰는 줄바꿈이다. 본문은 XML 규칙을 어긴 곳이 있어 복구하며 읽는다.
    text = source[start : end + len("</CORRECTION>")].replace("&cr;", " ")
    parser = etree.XMLParser(recover=True, resolve_entities=False, no_network=True, load_dtd=False)
    root = etree.fromstring(text, parser)
    if root is None:
        raise NoticeFormatError("정정신고서의 구조를 읽을 수 없다")
    full = _text(root)
    shared = _REASON_LINE.search(full)
    items = [
        item
        for table in root.iter("TABLE")
        for item in _read_table(table, shared[1] if shared else "")
    ]
    return Notice(tuple(items), full)


def _read_table(table: etree._Element, shared_reason: str) -> list[CorrectionItem]:
    header = table.find("THEAD/TR")
    if header is None:
        return []
    names = [_squeeze(_text(cell)) for cell in header]
    columns = {
        key: index
        for key in (_HEADER_ITEM, _HEADER_ORDERED, _HEADER_REASON, _HEADER_BEFORE, _HEADER_AFTER)
        for index, name in reversed(list(enumerate(names)))
        if name.startswith(key)
    }
    if _HEADER_REASON not in columns and not {_HEADER_BEFORE, _HEADER_AFTER} <= columns.keys():
        return []
    # 정정 전후 금액을 비교한 표("구분 | 정정전 | 정정후 | 차이")는 정정 항목 목록이 아니다.
    if _HEADER_ITEM not in columns:
        return []

    items: list[CorrectionItem] = []
    for row in _expand(table, len(names)):
        cell = {key: row[index] for key, index in columns.items()}
        ordered = cell.get(_HEADER_ORDERED, "").strip()
        items.append(
            CorrectionItem(
                item=cell[_HEADER_ITEM],
                reason=cell.get(_HEADER_REASON, "") or shared_reason,
                before=cell.get(_HEADER_BEFORE, ""),
                after=cell.get(_HEADER_AFTER, ""),
                ordered=ordered.upper() in _ORDERED_YES if ordered.strip("- ") else None,
            )
        )
    return items


def _expand(table: etree._Element, width: int) -> list[list[str]]:
    """세로로 병합된 칸을 아래 행에도 채운다. 여러 항목이 정정사유 하나를 함께 쓴다."""
    rows: list[list[str]] = []
    pending: dict[int, tuple[str, int]] = {}
    for row in table.iterfind("TBODY/TR"):
        values = {x: text for x, (text, left) in pending.items() if left}
        pending = {x: (text, left - 1) for x, (text, left) in pending.items() if left > 1}
        x = 0
        for cell in row:
            while x in values:
                x += 1
            text = _text(cell)
            for offset in range(_size(cell, "COLSPAN")):
                values[x + offset] = text if offset == 0 else ""
                if (height := _size(cell, "ROWSPAN")) > 1:
                    pending[x + offset] = (values[x + offset], height - 1)
        rows.append([values.get(x, "") for x in range(width)])
    return rows


def _size(cell: etree._Element, name: str) -> int:
    text = cell.get(name, "1")
    return int(text) if re.fullmatch(r"[1-9]\d{0,2}", text) else 1


def _text(element: etree._Element) -> str:
    return " ".join(" ".join(str(part) for part in element.itertext()).split())


def _squeeze(text: str) -> str:
    return re.sub(r"\s", "", text)
