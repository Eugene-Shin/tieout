"""표준 항목 이름이 붙은 재무제표 표와, 첨부된 감사보고서의 재무제표 표를 만든다."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from tests.body_builder import BLANK, RCEPT_NO, document
from tests.notes_builder import table, unit
from tests.xbrl_builder import write_zip

INSTANT = ("제 25 기 2025.12.31 현재", "제 24 기 2024.12.31 현재")
DURATION = (
    "제 25 기 2025.01.01 부터 2025.12.31 까지",
    "제 24 기 2024.01.01 부터 2024.12.31 까지",
)


@dataclass(frozen=True)
class Tagged:
    """금액 칸마다 XBRL 항목 이름이 붙은 행. contexts는 칸마다의 컨텍스트 이름이다.

    concept가 비어 있으면 2023 사업연도까지의 본문처럼 칸에 항목 이름을 붙이지 않는다.
    """

    label: str
    concept: str
    amounts: Sequence[str]
    contexts: Sequence[str] = ()
    # None이면 부호 표시를 적지 않는다.
    negated: bool | None = False


def tagged(
    code: str,
    *rows: Tagged,
    terms: Sequence[str] = INSTANT,
    columns: Sequence[str] = ("제 25 기", "제 24 기"),
    unit_name: str = "원",
) -> str:
    title = "".join(f"<TR><TE>{line}</TE></TR>" for line in (*terms, f"(단위 : {unit_name})"))
    header = "".join(f"<TH>{text}</TH>" for text in (BLANK, *columns))
    body = "\n".join(_tagged_row(row) for row in rows)
    return (
        f'<TABLE-GROUP ACLASS="{{XBRL}}{code}">\n<TABLE><TBODY>{title}</TBODY></TABLE>\n'
        f"<TABLE><THEAD><TR>{header}</TR></THEAD>\n<TBODY>\n{body}\n</TBODY></TABLE></TABLE-GROUP>"
    )


def _tagged_row(row: Tagged) -> str:
    contexts = [*row.contexts, *[""] * (len(row.amounts) - len(row.contexts))]
    name = f'ACODE="{row.concept}" ' if row.concept else ""
    sign = "" if row.negated is None else f'ANEGATED="{"Y" if row.negated else "N"}"'
    cells = "".join(
        f"<TE {name}{f'ACONTEXT="{context}" ' if context else ''}{sign}>{amount or BLANK}</TE>"
        for amount, context in zip(row.amounts, contexts, strict=True)
    )
    return f"<TR><TE>{row.label}</TE>{cells}</TR>"


def audited(
    title: str,
    *rows: Sequence[str],
    header: Sequence[str] = ("과 목", "주석", "제 25(당) 기", "제 24(전) 기"),
    unit_name: str = "원",
) -> str:
    """감사보고서의 재무제표 하나. 제목과 단위를 적은 작은 표 다음에 금액 표가 온다."""
    return unit(unit_name, title) + "\n" + table([header], *rows)


def report(
    *blocks: str, attachment: str = "(첨부)재 무 제 표", code: str = "00760", first: str = ""
) -> str:
    return document(
        first,
        "<TITLE>독립된 감사인의 감사보고서</TITLE>",
        f"<TITLE>{attachment}</TITLE>",
        *blocks,
        "<TITLE>주석</TITLE>",
        audited("재무상태표", ("자산총계", "", "1,111,111", "2,222,222")),
        code=code,
    )


def build_filing(
    path: Path,
    *statements: str,
    separate: Sequence[str] = (),
    consolidated: Sequence[str] = (),
) -> Path:
    files = {f"{RCEPT_NO}.xml": document(*statements)}
    if separate:
        files[f"{RCEPT_NO}_00760.xml"] = report(*separate)
    if consolidated:
        files[f"{RCEPT_NO}_00761.xml"] = report(*consolidated, attachment="(첨부)연 결 재 무 제 표")
    return write_zip(path, files)
