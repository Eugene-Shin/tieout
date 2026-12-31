from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from tests.body_builder import RCEPT_NO, document
from tests.notes_builder import build_notes, paragraph, table, unit
from tests.xbrl_builder import write_zip
from worker.parsing.document import read_document
from worker.parsing.model import Precision, Scope
from worker.parsing.notes import (
    FilingNotes,
    NotePeriod,
    NoteTable,
    PrintedItem,
    load_notes,
    note_title,
    read_caption_period,
    read_period,
)

HEADER = [("구분", "당기말", "전기말")]
ROW = ("합계", "1,200", "(3,400)")
FISCAL_END = date(2025, 12, 31)


def _load(tmp_path: Path, *blocks: str) -> FilingNotes:
    return load_notes(build_notes(tmp_path / "b.zip", *blocks))


def _only(notes: FilingNotes) -> NoteTable:
    assert notes.problems == ()
    (found,) = notes.tables
    return found


def test_reads_a_note_table(tmp_path: Path) -> None:
    path = build_notes(
        tmp_path / "b.zip",
        paragraph("1. 일반사항"),
        paragraph("2. 재고자산당기말 및 전기말 현재 내역은 다음과 같습니다."),
        unit("천원"),
        table(HEADER, ROW),
    )
    notes = load_notes(path)
    found = _only(notes)
    assert (found.scope, found.number) == (Scope.SEPARATE, 2)
    assert found.heading.startswith("재고자산")
    assert found.columns == (("당기말",), ("전기말",))
    assert found.precision == Precision(-3)
    (row,) = found.rows
    assert row.labels == ("합계",)
    assert [cell.value for cell in row.cells] == [Decimal(1_200_000), Decimal(-3_400_000)]


@pytest.mark.parametrize(
    ("name", "digits"), [("천 원", -3), ("백만  원", -6), ("천 원, 주", -3), ("원", 0)]
)
def test_reads_a_unit_written_with_a_space(tmp_path: Path, name: str, digits: int) -> None:
    assert _only(_load(tmp_path, unit(name), table(HEADER, ROW))).precision == Precision(digits)


def test_records_where_each_row_is(tmp_path: Path) -> None:
    path = build_notes(tmp_path / "b.zip", unit(), table(HEADER, ROW, ("소계", "7,000", "8,000")))
    lines = read_document(path)[1].split("\n")
    for row in _only(load_notes(path)).rows:
        assert row.labels[0] in lines[row.line - 1]


def test_separates_scopes(tmp_path: Path) -> None:
    blocks = (unit(), table(HEADER, ROW))
    path = build_notes(tmp_path / "b.zip", *blocks, consolidated=blocks)
    assert [t.scope for t in load_notes(path).tables] == [Scope.CONSOLIDATED, Scope.SEPARATE]


def test_unfolds_merged_headers_and_labels(tmp_path: Path) -> None:
    header = [
        (('ROWSPAN="2"', "구분"), ('ROWSPAN="2"', "종류"), ('COLSPAN="2"', "당기말")),
        ("원가", "장부금액"),
    ]
    rows = [(('ROWSPAN="2"', "예금"), "보통", "1,000", "2,000"), ("정기", "3,000", "4,000")]
    found = _only(_load(tmp_path, unit(), table(header, *rows)))
    assert found.columns == (("당기말", "원가"), ("당기말", "장부금액"))
    assert [row.labels for row in found.rows] == [("예금", "보통"), ("예금", "정기")]


def test_does_not_read_an_amount_in_a_merged_cell(tmp_path: Path) -> None:
    rows = [("토지", ('ROWSPAN="2"', "5,000"), "1,000"), ("건물", "2,000")]
    found = _only(_load(tmp_path, unit(), table(HEADER, *rows)))
    assert [row.cells[0].value for row in found.rows] == [None, None]
    assert found.rows[0].cells[0].text == "5,000"


def test_header_inside_the_body(tmp_path: Path) -> None:
    header = [
        (('COLSPAN="3"', "(단위 : 원)"),),
        (('ROWSPAN="2"', "구분"), ('COLSPAN="2"', "당기말")),
        ("원가", "장부금액"),
    ]
    found = _only(_load(tmp_path, table(header, ROW, thead=False)))
    assert found.columns == (("당기말", "원가"), ("당기말", "장부금액"))
    assert len(found.rows) == 1


def test_accepts_stray_markup_characters(tmp_path: Path) -> None:
    rows = [("A & B <주1>", "1,000", "2,000")]
    found = _only(_load(tmp_path, paragraph("<당기말>"), unit(), table(HEADER, *rows)))
    assert found.rows[0].labels == ("A & B <주1>",)
    assert "<당기말>" in found.captions


def test_captions_belong_to_the_next_table(tmp_path: Path) -> None:
    footnote = table([("(주1)", "담보로 제공함")])
    notes = _load(
        tmp_path,
        paragraph("(당기)"),
        unit(),
        table(HEADER, ROW),
        footnote,
        table(HEADER, ROW),
        paragraph("(전기)"),
        unit(),
        table(HEADER, ROW),
    )
    captions = [t.captions for t in notes.tables]
    # 설명 없이 이어지는 표에는 단위만 남긴다.
    assert captions == [("(당기)", "(단위: 원)"), ("(단위: 원)",), ("(전기)", "(단위: 원)")]


def test_note_numbers(tmp_path: Path) -> None:
    grid = (unit(), table(HEADER, ROW))
    notes = _load(
        tmp_path,
        paragraph("1. 일반사항"),
        paragraph("2.8. 재고자산은 저가로 측정합니다."),
        *grid,
        paragraph("2. 회계정책은 다음과 같습니다. 3. 현금및현금성자산"),
        *grid,
        paragraph("17. 이 번호는 목록일 뿐입니다."),
        *grid,
    )
    assert [(t.number, t.heading) for t in notes.tables] == [
        (1, "일반사항"),
        (3, "현금및현금성자산"),
        (3, "현금및현금성자산"),
    ]


@pytest.mark.parametrize(
    ("blocks", "reason"),
    [
        ([table(HEADER, ROW)], "표시 없음"),
        ([unit("주"), table(HEADER, ROW)], "주"),
        ([unit("원, 천원"), table(HEADER, ROW)], "원, 천원"),
        ([unit(), table([], ROW)], "머리글을 찾을 수 없음"),
        ([unit(), table(HEADER, ("1,000", "가", "나"))], "금액 열"),
        ([unit(), table(HEADER, ("합계", "1,000"))], "열 수가 다름"),
        ([unit(), table(HEADER, ROW, ("소계", "1,000"))], "칸 수가 다름"),
        (
            [
                unit(),
                table(HEADER, ("가", ('ROWSPAN="2"', "나"), "1,000"), (('COLSPAN="2"', "다"),)),
            ],
            "서로 겹침",
        ),
        ([unit(), table(HEADER, (('ROWSPAN="0"', "합계"), "1,000", "1,000"))], "ROWSPAN"),
        ([unit(), "<TABLE><TBODY><TR><TD>1,000</TR></TBODY></TABLE>"], "XML 형식"),
        (['<TABLE-GROUP ACLASS="{XBRL}NT_S_D810005">', unit(), table(HEADER, ROW)], "상세 태깅"),
    ],
)
def test_unreadable_tables_are_reported(tmp_path: Path, blocks: list[str], reason: str) -> None:
    notes = _load(tmp_path, *blocks)
    assert notes.tables == ()
    (problem,) = notes.problems
    assert reason in problem.reason
    assert problem.scope is Scope.SEPARATE
    assert problem.line > 0


@pytest.mark.parametrize(
    ("text", "period"),
    [
        ("당기말", NotePeriod(0)),
        ("전 기", NotePeriod(1)),
        ("전전기말", NotePeriod(2)),
        ("당기초", NotePeriod(0, opening=True)),
        ("제 26(당) 기", NotePeriod(0)),
        ("2024.12.31", NotePeriod(1)),
        ("2025년 12월 31일 현재", NotePeriod(0)),
        ("2024년", NotePeriod(1)),
        ("2025.06.30", None),
        ("2026년", None),
        ("당기손익", None),
        ("전기로", None),
        ("합계", None),
    ],
)
def test_read_period(text: str, period: NotePeriod | None) -> None:
    assert read_period(text, FISCAL_END) == period


@pytest.mark.parametrize(
    ("text", "period"),
    [
        ("(당기말)", NotePeriod(0)),
        ("내역은 다음과 같습니다.② 전기", NotePeriod(1)),
        ("<전기>", NotePeriod(1)),
        ("당기말 및 전기말 현재 내역은 다음과 같습니다.", None),
        ("당기와 전기", None),
        ("(단위: 원)", None),
    ],
)
def test_read_caption_period(text: str, period: NotePeriod | None) -> None:
    assert read_caption_period(text) == period


def test_subject_is_kept_for_following_tables(tmp_path: Path) -> None:
    grid = table([("구분", "금액")], ("합계", "1,000"))
    notes = _load(
        tmp_path,
        paragraph("1. 금융수익 및 금융원가"),
        unit(),
        grid,
        paragraph("(1) 금융수익의 내역"),
        paragraph("&lt;당기&gt;"),
        unit(),
        grid,
        paragraph("&lt;전기&gt;"),
        unit(),
        grid,
        paragraph("2. 법인세"),
        unit(),
        grid,
    )
    assert [table.subject for table in notes.tables] == [
        "1. 금융수익 및 금융원가",
        "(1) 금융수익의 내역",
        "(1) 금융수익의 내역",
        "2. 법인세",
    ]


def test_reads_items_printed_in_the_statements(tmp_path: Path) -> None:
    def group(name: str, *rows: str, unit: str = "(단위 : 천원)") -> str:
        return f'<TABLE-GROUP ACLASS="{{XBRL}}{name}">{unit}{"".join(rows)}</TABLE-GROUP>'

    def row(label: str, *amounts: str) -> str:
        cells = "".join(f'<TE ACODE="a_B">{text}</TE>' for text in amounts)
        return f"<TR><TE>{label}</TE>{cells}</TR>"

    notes = _load(
        tmp_path,
        group(
            "BS_S", row("Ⅰ. 재고 & 자산", "(1,000)", "주1"), row("재고", "2,000"), row("</P>", "3")
        ),
        group("CF_C1", row("현금", "1")),
        group("CIS_C2", row("매출액", "5")),
        group("IS_C1", row("매출", "5"), unit=""),
    )
    assert notes.printed == {
        (Scope.SEPARATE, "a_B"): PrintedItem(
            frozenset({"Ⅰ. 재고 & 자산", "재고"}),
            frozenset({Decimal(1_000_000), Decimal(2_000_000)}),
        ),
        (Scope.CONSOLIDATED, "a_B"): PrintedItem(frozenset({"매출액"}), frozenset({Decimal(5000)})),
    }


def test_a_document_without_titles_has_no_notes(tmp_path: Path) -> None:
    path = write_zip(tmp_path / "d.zip", {f"{RCEPT_NO}.xml": document("<P>제목 없음</P>")})
    assert load_notes(path).tables == ()


def test_reads_the_summary_apart_from_the_notes(tmp_path: Path) -> None:
    """요약재무정보는 제목만으로 연결·별도를 가릴 수 없다."""
    blocks = [
        "<TITLE>1. 요약재무정보</TITLE>",
        unit("백만원"),
        table(HEADER, ROW),
        "<TITLE>2. 연결재무제표</TITLE>",
        unit(),
        table(HEADER, ROW),
    ]
    notes = load_notes(write_zip(tmp_path / "b.zip", {f"{RCEPT_NO}.xml": document(*blocks)}))
    (found,) = notes.summary
    assert (found.scope, found.precision) == (None, Precision(-6))
    assert notes.tables == ()


@pytest.mark.parametrize(
    ("heading", "title"),
    [
        ("퇴직급여", "퇴직급여"),
        ("재고자산당기말 현재 재고자산의 내역은 다음과 같습니다.", "재고자산"),
        ("무형자산14.1 당기말 및 전기말 현재 무형자산의 내역", "무형자산"),
        ("리스가. 사용권자산", "리스"),
        ("유형자산 :12.1 유형자산 내역", "유형자산"),
        ("당기손익-공정가치측정금융자산(1) 보고기간 종료일 현재", "당기손익-공정가치측정금융자산"),
        ("고객과의 계약에서 생기는 수익(1) 당사는", "고객과의 계약에서 생기는 수익"),
        ("주당이익주당이익은 보통주 1주에 대한 이익입니다.", "주당이익"),
        ("연결회사의 차입금", "연결회사의 차입금"),
        ("법인세비용과 당기법인세자산", "법인세비용과 당기법인세자산"),
        ("재고자산연결회사는 재고자산을", "재고자산"),
        # 제목이 어디서 끝나는지 모르면 비운다.
        ("일반사항 이 재무제표는 원가를 기준으로 작성하였습니다.", ""),
    ],
)
def test_a_note_title_is_cut_from_the_text_after_it(heading: str, title: str) -> None:
    assert note_title(heading) == title
