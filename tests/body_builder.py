"""DART 공시 원본(document.xml)의 재무제표 표와 같은 모양의 작은 압축 파일을 만든다."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from tests.xbrl_builder import write_zip

RCEPT_NO = "20260318000001"
# 빈칸은 전각 공백 한 글자로 들어온다.
BLANK = "　"


@dataclass(frozen=True)
class TableSpec:
    """rows의 첫 칸은 행 이름이다. header는 thead의 행을 그대로 적는다."""

    code: str
    rows: Sequence[Sequence[str]]
    header: str
    title: Sequence[str] = ()
    unit: str = "(단위 : 원)"


def balance_sheet(
    *rows: Sequence[str], scope: str = "S", years: Sequence[int] = (2025, 2024), unit: str = "원"
) -> TableSpec:
    terms = [(f"제 {year - 2000} 기", year) for year in years]
    return TableSpec(
        code=f"BS_{scope}",
        rows=rows,
        header=f"<TR><TH>{BLANK}</TH>" + "".join(f"<TH>{term}</TH>" for term, _ in terms) + "</TR>",
        title=[f"{term} {year}.12.31 현재" for term, year in terms],
        unit=f"(단위 : {unit})",
    )


def equity_statement(
    columns: Sequence[str], *rows: Sequence[str], scope: str = "S", unit: str = "원"
) -> TableSpec:
    """두 줄 머리글: '자본' 아래에 자본 구성요소 열이 놓인다."""
    return TableSpec(
        code=f"EF_{scope}",
        rows=rows,
        header=f'<TR><TH ROWSPAN="2">{BLANK}</TH><TH COLSPAN="{len(columns)}">자본</TH></TR>'
        "<TR>" + "".join(f"<TH>{column}</TH>" for column in columns) + "</TR>",
        title=["제 25 기 2025.01.01 부터 2025.12.31 까지"],
        unit=f"(단위 : {unit})",
    )


def table_group(spec: TableSpec) -> str:
    title = "\n".join(f"<TR><TE>{line}</TE></TR>" for line in (*spec.title, spec.unit))
    rows = "\n".join(
        "<TR>" + "".join(f"<TE>{cell or BLANK}</TE>" for cell in row) + "</TR>" for row in spec.rows
    )
    return (
        f'<TABLE-GROUP ACLASS="{{XBRL}}{spec.code}">\n<TITLE ATOC="Y">재무제표</TITLE>\n'
        f"<TABLE><TBODY>{title}</TBODY></TABLE>\n"
        f"<TABLE><THEAD>{spec.header}</THEAD>\n<TBODY>\n{rows}\n</TBODY></TABLE>\n</TABLE-GROUP>"
    )


def cover(company: str = "00000001", year: str = "2025") -> str:
    """문서 첫머리의 회사 번호와 사업연도."""
    return (
        f'<COMPANY-NAME AREGCIK="{company}">비공개회사</COMPANY-NAME>'
        f'<TU AUNIT="PERIODFROM" AUNITVALUE="{year}0101">{year}년 01월 01일</TU>'
        f'<TU ALIGN="CENTER" AUNIT="PERIODTO" AUNITVALUE="{year}1231">{year}년 12월 31일</TU>'
    )


def document(*groups: str, code: str = "11011") -> str:
    # 재무제표 밖에는 형식이 깨진 태그가 있을 수 있다.
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n<DOCUMENT>'
        f'<DOCUMENT-NAME ACODE="{code}">보고서</DOCUMENT-NAME>\n<P>A & B <주1></P>\n'
        + "\n".join(groups)
        + "\n</DOCUMENT>"
    )


def build_body(path: Path, *tables: TableSpec) -> Path:
    return write_zip(
        path,
        {
            f"{RCEPT_NO}_00760.xml": document(),
            f"{RCEPT_NO}.xml": document(*(table_group(table) for table in tables)),
        },
    )


def build_draft(path: Path, *blocks: str, code: str = "11011") -> Path:
    """공시 전 파일(.dsd). 공개된 구조 설명을 따랐고 실제 편집기 파일로는 확인하지 못했다."""
    content = document(*blocks, code=code)
    return write_zip(path, {"contents.xml": content, "meta.xml": "<meta/>"})
