"""DART 공시 원본(document.xml)의 주석과 같은 모양의 작은 압축 파일을 만든다."""

from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path

from tests.body_builder import RCEPT_NO, document
from tests.xbrl_builder import FactSpec, write_zip

type Cell = str | tuple[str, str]


def paragraph(text: str) -> str:
    return f"<P>{text}</P>"


def unit(name: str = "원", caption: str = "") -> str:
    return f'<TABLE BORDER="0"><TBODY>{_row("TD", (caption, f"(단위: {name})"))}</TBODY></TABLE>'


def table(header: Sequence[Sequence[Cell]], *rows: Sequence[Cell], thead: bool = True) -> str:
    """병합된 칸은 (속성, 글자)로 적는다. thead가 False면 머리글도 TBODY에 넣는다."""
    head = "\n".join(_row("TH" if thead else "TD", row) for row in header)
    body = "\n".join(_row("TD", row) for row in rows)
    if not thead:
        return f'<TABLE BORDER="1"><TBODY>\n{head}\n{body}\n</TBODY></TABLE>'
    return f'<TABLE BORDER="1"><THEAD>{head}</THEAD>\n<TBODY>\n{body}\n</TBODY></TABLE>'


def _row(tag: str, cells: Sequence[Cell]) -> str:
    pairs = [("", cell) if isinstance(cell, str) else cell for cell in cells]
    return (
        "<TR>"
        + "".join(f"<{tag} {attribute}>{text}</{tag}>" for attribute, text in pairs)
        + "</TR>"
    )


def statement(facts: Sequence[FactSpec], label: str = "") -> str:
    """표준 항목 이름이 붙은 재무상태표. XBRL과 같은 금액을 적는다."""
    rows = "".join(
        f'<TR><TE>{label}</TE><TE ACODE="{f.concept}">{Decimal(f.value):,}</TE></TR>' for f in facts
    )
    return f'<TABLE-GROUP ACLASS="{{XBRL}}BS_S">(단위 : 원){rows}</TABLE-GROUP>'


def build_notes(path: Path, *separate: str, consolidated: Sequence[str] = ()) -> Path:
    blocks = [
        "<TITLE>3. 연결재무제표 주석</TITLE>",
        *consolidated,
        "<TITLE>4. 재무제표</TITLE>",
        "<TITLE>5. 재무제표 주석</TITLE>",
        *separate,
        "<TITLE>6. 배당에 관한 사항</TITLE>",
        unit(),
        table([("구분", "당기")], ("배당금", "1,000")),
    ]
    return write_zip(path, {f"{RCEPT_NO}.xml": document(*blocks)})
