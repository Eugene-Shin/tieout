import json
from dataclasses import asdict
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from eval.corrections import collect
from eval.corrections.collect import Status, chains, collect_one, report_title, sample_order
from eval.corrections.diff import Pattern, compare_reports
from eval.corrections.notice import NoticeFormatError, decode_document, read_notice
from eval.corrections.reason import Reason, classify_reasons
from tests.xbrl_builder import (
    NAMESPACES,
    SEPARATE,
    FactSpec,
    RelationSpec,
    ReportSpec,
    legacy_members,
    members,
    write_zip,
)
from worker.collectors.opendart import DartNotFoundError, Filing, OpenDartClient

HEADER = "<TR><TH>항 목</TH><TH>정정사유 </TH><TH>정 정 전</TH><TH>정 정 후</TH></TR>"


def _notice(rows: str, header: str = HEADER, preface: str = "") -> str:
    return (
        f"<DOCUMENT><CORRECTION><P>1. 정정대상 공시서류 : 사업보고서</P>{preface}"
        f"<TABLE><THEAD>{header}</THEAD><TBODY>{rows}</TBODY></TABLE></CORRECTION>"
    )


def test_reads_items_and_fills_merged_reason() -> None:
    notice = read_notice(
        _notice(
            "<TR><TD>2. 연결재무제표&cr;재무상태표</TD><TD ROWSPAN='2'>기재 오류</TD>"
            "<TD>1,000</TD><TD>1,001</TD></TR>"
            "<TR><TD>VII. 주주에 관한 사항</TD><TD>-</TD><TD>추가</TD></TR>"
        )
    )
    assert [(i.item, i.reason, i.before, i.after) for i in notice.items] == [
        ("2. 연결재무제표 재무상태표", "기재 오류", "1,000", "1,001"),
        ("VII. 주주에 관한 사항", "기재 오류", "-", "추가"),
    ]
    assert notice.reasons == ("기재 오류",)
    assert notice.touches_statements


@pytest.mark.parametrize(
    ("cell", "expected"), [("예", True), ("아니오", False), ("미해당", False), ("-", None)]
)
def test_reads_whether_regulator_ordered(cell: str, expected: bool | None) -> None:
    header = (
        "<TR><TH>항 목</TH><TH>정정요구ㆍ명령 관련 여부</TH><TH>정정사유</TH>"
        "<TH>정 정 전</TH><TH>정 정 후</TH></TR>"
    )
    row = f"<TR><TD>재무제표</TD><TD>{cell}</TD><TD>오기</TD><TD>1</TD><TD>2</TD></TR>"
    assert read_notice(_notice(row, header)).items[0].ordered is expected


def test_reads_reason_written_once_outside_table() -> None:
    header = "<TR><TH>항 목</TH><TH>정 정 전</TH><TH>정 정 후</TH></TR>"
    notice = read_notice(
        _notice(
            "<TR><TD>재무제표</TD><TD>1</TD><TD>2</TD></TR>",
            header,
            "<P>3. 정정사유 : 손상차손 오류수정</P><P>4. 정정사항</P>",
        )
    )
    assert notice.reasons == ("손상차손 오류수정",)


def test_comparison_tables_are_not_items() -> None:
    header = "<TR><TH>구 분</TH><TH>정정전</TH><TH>정정후</TH><TH>차이</TH></TR>"
    rows = "<TR><TD>자산</TD><TD>1</TD><TD>2</TD><TD>1</TD></TR>"
    assert read_notice(_notice(rows, header)).items == ()


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        ("III. 재무에 관한 사항 4. 재무제표", True),
        ("1. 요약재무정보", True),
        ("5. 재무제표 주석 30. 특수관계자", False),
        ("대차대조표일 이후 후속사건", False),
        ("VIII. 임원 및 직원", False),
    ],
)
def test_statement_items(item: str, expected: bool) -> None:
    row = f"<TR><TD>{item}</TD><TD>오기</TD><TD>1</TD><TD>2</TD></TR>"
    assert read_notice(_notice(row)).touches_statements is expected


def test_unreadable_table_falls_back_to_whole_text() -> None:
    notice = read_notice("<CORRECTION><P>재무상태표를 고침</P></CORRECTION>")
    assert notice.items == ()
    assert notice.touches_statements


def test_missing_notice_is_an_error() -> None:
    with pytest.raises(NoticeFormatError):
        read_notice("<DOCUMENT/>")


def test_decodes_cp949_even_if_declared_utf8() -> None:
    source = '<?xml version="1.0" encoding="utf-8"?>정정'
    assert decode_document(source.encode("cp949")) == source
    with pytest.raises(NoticeFormatError):
        decode_document(b"\xff\xff\xff")


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("회계정책 변경에 따른 소급 적용", Reason.POLICY),
        ("전기 오류 수정으로 재무제표 재작성", Reason.RESTATEMENT),
        ("증권선물위원회의 감리 지적사항", Reason.RESTATEMENT),
        ("매출인식시기 오류와 관련하여 재무제표를 재작성", Reason.RESTATEMENT),
        ("수익인식기준 오류로 인한 정정", Reason.RESTATEMENT),
        ("공사진행률 오류에 대한 영향 조정", Reason.RESTATEMENT),
        ("기재 오류, 재무제표 재작성", Reason.REISSUE),
        ("재감사에 따른 재무제표 재작성", Reason.REISSUE),
        ("감사보고서 제출에 따른 정정", Reason.AUDIT),
        ("전환사채의 계정 재분류", Reason.PRESENTATION),
        ("XBRL 서식 입력 오류", Reason.XBRL),
        ("단순 오기", Reason.CLERICAL),
        ("기재정정", Reason.GENERAL),
        ("(주1)", Reason.UNKNOWN),
    ],
)
def test_classifies_reason_by_words(reason: str, expected: Reason) -> None:
    assert classify_reasons([reason]) is expected


ROLES = {"ifrs_Assets": "D210000", "ifrs-full_Assets": "D210000", "ifrs-full_Equity": "D610000"}


def _report(
    path: Path,
    *facts: FactSpec,
    namespaces: dict[str, str] | None = None,
    weight: str = "1",
) -> Path:
    concepts = {fact.concept.replace(":", "_") for fact in facts}
    files = members(
        ReportSpec(
            facts,
            [RelationSpec("a_T", {"a_I": weight})],
            namespaces=NAMESPACES | (namespaces or {}),
        )
    )
    links = "".join(
        '<link:presentationLink xlink:role="http://dart.fss.or.kr/role/ifrs/'
        f'dart_2024-06-30_role-{ROLES.get(concept, "D822100")}">'
        f'<link:loc xlink:label="{concept}" xlink:href="x.xsd#{concept}"/></link:presentationLink>'
        for concept in sorted(concepts)
    )
    files["entity00000001_2025-12-31_pre.xml"] = (
        '<link:linkbase xmlns:link="http://www.xbrl.org/2003/linkbase" '
        f'xmlns:xlink="http://www.w3.org/1999/xlink">{links}</link:linkbase>'
    )
    return write_zip(path, files)


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ("5000000", "-5000000", Pattern.SIGN),
        ("5000000", "5000000000", Pattern.UNIT),
        ("5000000", "50000000", Pattern.DIGITS),
        ("123456000000", "123457000000", Pattern.ROUNDING),
        ("123456000000", "123956000000", Pattern.TYPO),
        ("123456000000", "124356000000", Pattern.TYPO),
        ("123456000000", "12356000000", Pattern.TYPO),
        ("123456000000", "987654000000", Pattern.AMOUNT),
        ("4331342", "4331342393", Pattern.UNIT),
        ("0", "5000000", Pattern.ADDED),
        ("5000000", "0", Pattern.REMOVED),
    ],
)
def test_names_the_shape_of_a_change(
    tmp_path: Path, before: str, after: str, expected: Pattern
) -> None:
    result = compare_reports(
        _report(tmp_path / "a.zip", FactSpec("ifrs-full:Assets", before)),
        _report(tmp_path / "b.zip", FactSpec("ifrs-full:Assets", after)),
    )
    (change,) = result.changes
    assert change.pattern is expected
    assert change.statements == ("재무상태표",)
    assert (change.before, change.after) == (Decimal(before), Decimal(after))
    assert result.has_changed_amount is (expected not in {Pattern.ADDED, Pattern.REMOVED})


PRIOR, COMPONENT = "2024-12-31", "ifrs-full:RetainedEarningsMember"


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        (
            [FactSpec("ifrs-full:Assets", "7000000")],
            [FactSpec("ifrs-full:Equity", "7000000")],
            {Pattern.ITEM},
        ),
        (
            [
                FactSpec("ifrs-full:Assets", "7000000"),
                FactSpec("ifrs-full:Assets", "7000000", period=PRIOR),
            ],
            [
                FactSpec("ifrs-full:Assets", "9100000"),
                FactSpec("ifrs-full:Assets", "7000000", period=PRIOR),
            ],
            {Pattern.PERIOD},
        ),
        (
            [
                FactSpec("ifrs-full:Assets", "7000000"),
                FactSpec("ifrs-full:Assets", "7000000", member=SEPARATE),
            ],
            [
                FactSpec("ifrs-full:Assets", "9100000"),
                FactSpec("ifrs-full:Assets", "7000000", member=SEPARATE),
            ],
            {Pattern.SCOPE},
        ),
        (
            [FactSpec("ifrs-full:Equity", "7000000")],
            [FactSpec("ifrs-full:Equity", "7000000", component=COMPONENT)],
            {Pattern.COLUMN},
        ),
    ],
)
def test_names_where_a_misplaced_amount_belongs(
    tmp_path: Path, before: list[FactSpec], after: list[FactSpec], expected: set[Pattern]
) -> None:
    result = compare_reports(
        _report(tmp_path / "a.zip", *before), _report(tmp_path / "b.zip", *after)
    )
    assert {change.pattern for change in result.changes} == expected


def test_equal_amount_that_was_not_corrected_is_not_a_move(tmp_path: Path) -> None:
    equity = FactSpec("ifrs-full:Equity", "7000000")
    result = compare_reports(
        _report(tmp_path / "a.zip", FactSpec("ifrs-full:Assets", "7000000"), equity),
        _report(tmp_path / "b.zip", FactSpec("ifrs-full:Assets", "9100000"), equity),
    )
    assert [change.pattern for change in result.changes] == [Pattern.AMOUNT]


def test_counts_changed_formulas_and_keeps_consolidated_assets(tmp_path: Path) -> None:
    facts = [
        FactSpec("ifrs-full:Assets", "9000000"),
        FactSpec("ifrs-full:Assets", "8000000", member=SEPARATE),
        FactSpec("ifrs-full:Assets", "9900000", period=PRIOR),
    ]
    result = compare_reports(
        _report(tmp_path / "a.zip", *facts, weight="1"),
        _report(tmp_path / "b.zip", *facts, weight="-1"),
    )
    assert result.changes == ()
    assert result.formulas == 1
    assert result.assets == Decimal(9000000)


def test_new_prefix_of_the_same_item_is_not_a_change(tmp_path: Path) -> None:
    assets = [FactSpec(f"{prefix}:Assets", "7000000") for prefix in ("ifrs", "ifrs-full")]
    before = _report(tmp_path / "a.zip", assets[0], namespaces={"ifrs": "http://old"})
    result = compare_reports(before, _report(tmp_path / "b.zip", assets[1]))
    assert result.changes == ()
    assert result.compared == 1


def test_legacy_filing_lists_only_changed_items(tmp_path: Path) -> None:
    role = "http://dart.fss.or.kr/role/ifrs/dart_2013-02-01_role-D210000"
    spaces = {"dart": "http://dart.fss.or.kr/taxonomy/2013-02-01/ifrs/dart", "ifrs": "http://old"}
    paths = [
        write_zip(
            tmp_path / f"{value}.zip",
            legacy_members(
                ReportSpec(
                    [FactSpec("ifrs:Assets", value), FactSpec("ifrs:Unlisted", value)],
                    [RelationSpec("ifrs_Assets", {"ifrs_CurrentAssets": "1"}, role=role)],
                    namespaces=spaces,
                ),
                presented=[role],
            ),
        )
        for value in ("5000000", "-5000000")
    ]
    result = compare_reports(*paths)
    assert {change.concept: change.statements for change in result.changes} == {
        "ifrs-full_Assets": ("재무상태표",),
        "ifrs-full_Unlisted": (),
    }
    assert result.assets == Decimal(-5000000)


def test_notes_and_missing_zeros_are_ignored(tmp_path: Path) -> None:
    note, zero = "ifrs-full:NoteOnly", FactSpec("ifrs-full:Equity", "0")
    asset = FactSpec("ifrs-full:Assets", "7000000")
    result = compare_reports(
        _report(tmp_path / "a.zip", asset, FactSpec(note, "1000000"), zero),
        _report(tmp_path / "b.zip", asset, FactSpec(note, "2000000")),
    )
    assert result.changes == ()
    assert result.compared == 1


def _filing(rcept_no: str, name: str, corp: str = "00000001") -> Filing:
    return Filing(rcept_no, corp, "회사", name, rcept_no[:8], "", "000001")


ORIGINAL = _filing("20250310000001", "사업보고서 (2024.12)")
FIRST = _filing("20250320000001", "[기재정정]사업보고서 (2024.12)")
SECOND = _filing("20250410000001", "[기재정정]사업보고서 (2024.12)")
OTHER = _filing("20250401000001", "[첨부정정]사업보고서 (2024.12)", "00000002")


def test_chain_puts_the_latest_earlier_filing_first() -> None:
    earlier = chains([SECOND, ORIGINAL, OTHER, FIRST])
    assert earlier[SECOND.rcept_no] == (FIRST, ORIGINAL)
    assert earlier[ORIGINAL.rcept_no] == ()
    assert report_title(SECOND) == "사업보고서 (2024.12)"


def test_sample_order_is_fixed_and_only_body_corrections() -> None:
    once = sample_order([ORIGINAL, FIRST, SECOND, OTHER])
    assert once == sample_order([OTHER, SECOND, SECOND, FIRST, ORIGINAL])
    assert {filing.rcept_no for filing in once} == {FIRST.rcept_no, SECOND.rcept_no}


class FakeClient(OpenDartClient):
    """정해 둔 접수번호만 파일이 있는 것처럼 답한다."""

    def __init__(self, folder: Path, notice: str | None, xbrl: set[str]) -> None:
        super().__init__("k" * 40, folder, http=httpx.Client())
        self._folder, self._notice_text, self._xbrl = folder, notice, xbrl

    def correction_notice(self, rcept_no: str) -> Path:
        if self._notice_text is None:
            raise DartNotFoundError("014", "없음")
        path = self._folder / "notice.xml"
        path.write_text(self._notice_text, encoding="utf-8")
        return path

    def xbrl(self, rcept_no: str, report_code: object) -> Path:
        if rcept_no not in self._xbrl:
            raise DartNotFoundError("014", "없음")
        return self._folder


STATEMENT = _notice("<TR><TD>재무제표</TD><TD>오기</TD><TD>1</TD><TD>2</TD></TR>")
STAFF = _notice("<TR><TD>임원</TD><TD>오기</TD><TD>1</TD><TD>2</TD></TR>")


@pytest.mark.parametrize(
    ("notice", "xbrl", "status", "before"),
    [
        (None, set(), Status.NO_NOTICE, None),
        (STAFF, {SECOND.rcept_no}, Status.NOT_STATEMENT, None),
        (STATEMENT, set(), Status.NO_AFTER, None),
        (STATEMENT, {SECOND.rcept_no}, Status.NO_BEFORE, None),
        (STATEMENT, {SECOND.rcept_no, ORIGINAL.rcept_no}, Status.PAIR, ORIGINAL.rcept_no),
        (
            STATEMENT,
            {SECOND.rcept_no, FIRST.rcept_no, ORIGINAL.rcept_no},
            Status.PAIR,
            FIRST.rcept_no,
        ),
    ],
)
def test_collects_the_pair(
    tmp_path: Path, notice: str | None, xbrl: set[str], status: Status, before: str | None
) -> None:
    row = collect_one(FakeClient(tmp_path, notice, xbrl), SECOND, (FIRST, ORIGINAL))
    assert (row.status, row.before) == (status, before)


def test_collected_rows_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "collected.jsonl"
    assert collect.load_collected(path) == []
    row = collect.Collected(Status.PAIR, "1", "회사", "보고서", "2", "1")
    path.write_text(json.dumps(asdict(row)) + "\n", encoding="utf-8")
    assert collect.load_collected(path) == [row]


def test_year_is_split_into_quarters() -> None:
    assert collect._quarters(2024)[0] == (date(2024, 1, 1), date(2024, 3, 31))
    assert collect._quarters(2024)[-1] == (date(2024, 10, 1), date(2024, 12, 31))
