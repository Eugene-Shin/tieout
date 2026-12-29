import zipfile
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from tests.body_builder import (
    RCEPT_NO,
    balance_sheet,
    build_body,
    build_draft,
    document,
    equity_statement,
    table_group,
)
from tests.xbrl_builder import write_zip
from worker.parsing.body import Statement, load_body
from worker.parsing.document import AuditReportOnlyError, DocumentFormatError, read_document
from worker.parsing.model import Scope

BS = (Statement.FINANCIAL_POSITION, Scope.SEPARATE)
EF = (Statement.CHANGES_IN_EQUITY, Scope.SEPARATE)


def test_balance_sheet_columns_are_dated_from_the_title(tmp_path: Path) -> None:
    body = load_body(
        build_body(
            tmp_path / "b.zip",
            balance_sheet(("자본", "", ""), ("자본금 (주1,22)", "1,700,000", "(500)")),
        )
    )
    table = body.tables[BS]
    assert table.columns == ("제 25 기", "제 24 기")
    assert table.column_dates == (date(2025, 12, 31), date(2024, 12, 31))
    assert [row.label for row in table.rows] == ["자본", "자본금 (주1,22)"]
    assert [cell.value for cell in table.rows[0].cells] == [None, None]
    assert [cell.value for cell in table.rows[1].cells] == [Decimal(1_700_000), Decimal(-500)]


def test_equity_columns_use_the_lowest_header(tmp_path: Path) -> None:
    body = load_body(
        build_body(
            tmp_path / "b.zip",
            equity_statement(("자본금", "자본 합계"), ("2025.12.31 (기말자본)", "1", "2")),
        )
    )
    assert body.tables[EF].columns == ("자본금", "자본 합계")
    assert body.tables[EF].column_dates == (None, None)


def test_header_cells_spanning_rows_and_columns(tmp_path: Path) -> None:
    table = equity_statement(("가", "나", "다", "라"), ("2025.12.31 (기말자본)", *"1234"))
    header = (
        '<TR><TH ROWSPAN="3"> </TH><TH COLSPAN="4">자본</TH></TR>'
        '<TR><TH COLSPAN="2">지배기업 지분</TH><TH ROWSPAN="2">비지배지분</TH>'
        '<TH ROWSPAN="2">자본 합계</TH></TR>'
        "<TR><TH>자본금</TH><TH>이익잉여금</TH></TR>"
    )
    group = table_group(table).replace(table.header, header)
    path = write_zip(tmp_path / "b.zip", {f"{RCEPT_NO}.xml": document(group)})
    assert load_body(path).tables[EF].columns == ("자본금", "이익잉여금", "비지배지분", "자본 합계")


def test_unmarked_tables_are_consolidated_next_to_separate_ones(tmp_path: Path) -> None:
    # 2022 사업연도까지는 연결 표를 `BS`, 별도 표를 `BS_S`로 적었다.
    unmarked = replace(balance_sheet(("자산총계", "900", "800")), code="BS")
    separate = balance_sheet(("자산총계", "700", "600"))
    body = load_body(build_body(tmp_path / "b.zip", unmarked, separate))
    values = {scope: table.rows[0].cells[0].value for (_, scope), table in body.tables.items()}
    assert values == {Scope.CONSOLIDATED: Decimal(900), Scope.SEPARATE: Decimal(700)}


def test_row_names_in_several_merged_columns(tmp_path: Path) -> None:
    # 묶음 이름을 왼쪽 칸에 세로로 병합한 자본변동표.
    header = (
        '<TR><TH COLSPAN="3" ROWSPAN="2"> </TH><TH COLSPAN="2">자본</TH></TR>'
        "<TR><TH>자본금</TH><TH>자본 합계</TH></TR>"
    )
    rows = (
        '<TR><TE COLSPAN="3">2025.01.01 (기초자본)</TE><TE>1</TE><TE>2</TE></TR>'
        '<TR><TE ROWSPAN="3">자본의 변동</TE><TE COLSPAN="2">배당</TE><TE></TE><TE>3</TE></TR>'
        '<TR><TE ROWSPAN="2">포괄손익</TE><TE>당기순이익</TE><TE></TE><TE>4</TE></TR>'
        "<TR><TE></TE><TE></TE><TE>5</TE></TR>"
        '<TR><TE COLSPAN="3">2025.12.31 (기말자본)</TE><TE>6</TE><TE>7</TE></TR>'
    )
    table = equity_statement(("자본금",), ("기말", "1"))
    group = table_group(table).replace(table.header, header)
    group = group.replace("<TR><TE>기말</TE><TE>1</TE></TR>", rows)
    read = load_body(write_zip(tmp_path / "b.zip", {f"{RCEPT_NO}.xml": document(group)}))
    assert read.problems == {}
    assert read.tables[EF].columns == ("자본금", "자본 합계")
    assert [(row.label, row.cells[1].value) for row in read.tables[EF].rows] == [
        ("2025.01.01 (기초자본)", Decimal(2)),
        ("배당", Decimal(3)),
        ("당기순이익", Decimal(4)),
        ("포괄손익", Decimal(5)),
        ("2025.12.31 (기말자본)", Decimal(7)),
    ]


@pytest.mark.parametrize("name", ["<TE>기말</TE>", '<TE COLSPAN="3">기말</TE>'])
def test_row_name_of_another_width_is_not_read(tmp_path: Path, name: str) -> None:
    table = equity_statement(("자본금",), ("기말", "1"))
    group = table_group(table).replace('<TH ROWSPAN="2">', '<TH ROWSPAN="2" COLSPAN="2">')
    group = group.replace("<TE>기말</TE>", name)
    read = load_body(write_zip(tmp_path / "b.zip", {f"{RCEPT_NO}.xml": document(group)}))
    assert read.problems == {EF: "'기말' 행의 칸 수가 머리글과 다름"}


@pytest.mark.parametrize("marked", ["BS_C", ""])
def test_unmarked_table_is_not_guessed(tmp_path: Path, marked: str) -> None:
    tables = [replace(balance_sheet(("자산총계", "900", "800")), code="BS")]
    if marked:
        # 연결 표가 따로 있으면 표시 없는 표가 무엇인지 알 수 없다.
        tables += [balance_sheet(("자산총계", "1", "1"), scope=scope) for scope in "CS"]
    body = load_body(build_body(tmp_path / "b.zip", *tables))
    assert body.tables == {}
    assert body.problems == dict.fromkeys(
        [(Statement.FINANCIAL_POSITION, scope) for scope in Scope],
        "표에 연결·별도 표시가 없음",
    )


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("1,234", Decimal(1234)),
        ("(1,234)", Decimal(-1234)),
        ("-1,234", Decimal(-1234)),
        ("△1,234", Decimal(-1234)),
        ("1234", Decimal(1234)),
        ("311,658,910.27", Decimal("311658910.27")),
        ("-", Decimal(0)),
        ("", None),
        ("12,34", None),
        ("주석 3", None),
        ("(1,234", None),
    ],
)
def test_amounts(tmp_path: Path, text: str, value: Decimal | None) -> None:
    body = load_body(build_body(tmp_path / "b.zip", balance_sheet(("자본금", text, "1"))))
    cell = body.tables[BS].rows[0].cells[0]
    assert (cell.text, cell.value) == (text, value)


def test_amounts_are_scaled_to_won(tmp_path: Path) -> None:
    body = load_body(
        build_body(tmp_path / "b.zip", balance_sheet(("자본금", "1,234", "(5)"), unit="백만원"))
    )
    table = body.tables[BS]
    assert table.precision.digits == -6
    assert [cell.value for cell in table.rows[0].cells] == [1_234_000_000, -5_000_000]


def test_rows_point_at_the_source_line(tmp_path: Path) -> None:
    path = build_body(tmp_path / "b.zip", balance_sheet(("자본금", "1,234", "5")))
    body = load_body(path)
    row = body.tables[BS].rows[0]
    assert body.file == f"{RCEPT_NO}.xml"
    text = document(table_group(balance_sheet(("자본금", "1,234", "5"))))
    assert "자본금" in text.splitlines()[row.line - 1]


def test_consolidated_and_separate_are_kept_apart(tmp_path: Path) -> None:
    body = load_body(
        build_body(
            tmp_path / "b.zip",
            balance_sheet(("자본금", "1", "1"), scope="C"),
            balance_sheet(("자본금", "2", "2"), scope="S"),
        )
    )
    assert {key[1]: t.rows[0].cells[0].value for key, t in body.tables.items()} == {
        Scope.CONSOLIDATED: 1,
        Scope.SEPARATE: 2,
    }


@pytest.mark.parametrize(
    ("old", "new", "problem"),
    [
        ("(단위 : 원)", "(단위 : USD)", "단위"),
        ("(단위 : 원)", "", "단위"),
        ("<TE>1</TE>", "", "칸 수"),
        ("<THEAD>", "<THEAD><b>", "XML"),
        ("제 24 기 2024.12.31 현재", "제 24 기", "기준일"),
        ("2024.12.31 현재", "2024.13.31 현재", "month"),
        ('ROWSPAN="1"', 'ROWSPAN="x"', "ROWSPAN"),
        ('ROWSPAN="1"', 'ROWSPAN="2"', "머리글"),
        ("<THEAD><TR><TH ", "<THEAD><TR></TR><TR><TH ", "머리글"),
    ],
)
def test_unreadable_table_is_reported_not_guessed(
    tmp_path: Path, old: str, new: str, problem: str
) -> None:
    group = table_group(balance_sheet(("자본금", "1", "2")))
    group = group.replace("<TH>　</TH>", '<TH ROWSPAN="1">　</TH>')
    assert old in group
    path = write_zip(tmp_path / "b.zip", {f"{RCEPT_NO}.xml": document(group.replace(old, new, 1))})
    body = load_body(path)
    assert BS not in body.tables
    assert problem in body.problems[BS]


def test_table_without_a_header_is_reported(tmp_path: Path) -> None:
    group = table_group(balance_sheet(("자본금", "1", "2")))
    group = group.replace("THEAD>", "TBODY>")
    path = write_zip(tmp_path / "b.zip", {f"{RCEPT_NO}.xml": document(group)})
    assert "표" in load_body(path).problems[BS]


def test_repeated_statement_is_not_chosen(tmp_path: Path) -> None:
    table = balance_sheet(("자본금", "1", "2"))
    body = load_body(build_body(tmp_path / "b.zip", table, table))
    assert BS not in body.tables
    assert "여러" in body.problems[BS]


def test_other_encodings(tmp_path: Path) -> None:
    text = document(table_group(balance_sheet(("자본금", "1", "2")))).replace("　", " ")
    path = tmp_path / "b.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"{RCEPT_NO}.xml", text.replace("utf-8", "euc-kr").encode("cp949"))
    assert load_body(path).tables[BS].rows[0].label == "자본금"


@pytest.mark.parametrize(
    "files",
    [
        {f"{RCEPT_NO}_00760.xml": "<DOCUMENT/>"},
        {f"{RCEPT_NO}.xml": "<DOCUMENT/>", "20260318000002.xml": "<DOCUMENT/>"},
    ],
)
def test_main_document_must_be_unique(tmp_path: Path, files: dict[str, str]) -> None:
    with pytest.raises(DocumentFormatError, match="본문"):
        load_body(write_zip(tmp_path / "b.zip", files))


def test_undecodable_document(tmp_path: Path) -> None:
    path = tmp_path / "b.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"{RCEPT_NO}.xml", b'<?xml version="1.0" encoding="utf-8"?>\xff\xff')
    with pytest.raises(DocumentFormatError, match="인코딩"):
        load_body(path)


def test_reads_cp949_text_declared_as_utf8(tmp_path: Path) -> None:
    """2022 사업연도까지의 공시에는 선언과 실제 인코딩이 다른 문서가 있다."""
    path = tmp_path / "b.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"{RCEPT_NO}.xml", document("<P>자본금</P>").encode("cp949"))
    assert "자본금" in read_document(path)[1]


def test_reads_a_member_name_that_starts_with_a_slash(tmp_path: Path) -> None:
    files = {f"/{RCEPT_NO}_00760.xml": document(), f"/{RCEPT_NO}.xml": document()}
    name, _ = read_document(write_zip(tmp_path / "b.zip", files))
    assert name == f"{RCEPT_NO}.xml"


def test_a_draft_has_a_fixed_name_and_tells_its_kind_inside(tmp_path: Path) -> None:
    table = balance_sheet(("자본금", "1,700,000", "500"))
    draft = load_body(build_draft(tmp_path / "a.dsd", table_group(table)))
    assert draft.file == "contents.xml"
    assert draft.tables == load_body(build_body(tmp_path / "b.zip", table)).tables
    for code in ("00760", "00761"):
        with pytest.raises(AuditReportOnlyError):
            load_body(build_draft(tmp_path / "c.dsd", code=code))
