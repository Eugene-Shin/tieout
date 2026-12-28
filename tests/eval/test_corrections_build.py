from pathlib import Path

import pytest

from eval.corrections.build import Kind, build_rows, kind_of, main_pattern, reason_of, summarize
from eval.corrections.collect import Collected, Status
from eval.corrections.diff import PairDiff, Pattern, compare_reports
from eval.corrections.notice import read_notice
from eval.corrections.reason import Reason
from tests.eval.test_corrections import _notice, _report
from tests.xbrl_builder import FactSpec

BEFORE, AFTER = "20250310000001", "20250320000001"


def _raw(tmp_path: Path, before: str, after: str, reason: str) -> Path:
    (tmp_path / "notice").mkdir()
    (tmp_path / "xbrl").mkdir()
    row = f"<TR><TD>재무제표</TD><TD>{reason}</TD><TD>1</TD><TD>2</TD></TR>"
    (tmp_path / "notice" / f"{AFTER}.xml").write_text(_notice(row), encoding="utf-8")
    for rcept_no, value in ((BEFORE, before), (AFTER, after)):
        _report(tmp_path / "xbrl" / f"{rcept_no}_11011.zip", FactSpec("ifrs-full:Assets", value))
    return tmp_path


def _collected(status: Status = Status.PAIR) -> Collected:
    before = BEFORE if status is Status.PAIR else None
    return Collected(status, "00000001", "회사", "[기재정정]사업보고서", AFTER, before)


def test_builds_a_row_for_each_pair(tmp_path: Path) -> None:
    collected = [_collected(), _collected(Status.NOT_STATEMENT)]
    (row,) = build_rows(collected, _raw(tmp_path, "5000000", "-5000000", "단순 오기"))
    assert (row["kind"], row["pattern"], row["reason"]) == (
        "잘못 적은 금액을 고침",
        "부호 반대",
        "기재 오류·누락",
    )
    assert row["changes"][0]["before"] == "5000000"
    summary = summarize(collected, [row])
    assert summary["짝의 종류"] == {"잘못 적은 금액을 고침": 1}
    assert summary["잘못 적은 금액을 고침"]["대표 모양"] == {"부호 반대": 1}


@pytest.mark.parametrize(
    ("cell", "preface", "expected"),
    [
        ("", "", Reason.UNKNOWN),
        ("기재정정", "", Reason.GENERAL),
        ("(주1)", "<P>감리 결과 반영</P>", Reason.RESTATEMENT),
    ],
)
def test_title_of_the_form_is_not_a_reason(cell: str, preface: str, expected: Reason) -> None:
    row = f"<TR><TD>재무제표</TD><TD>{cell}</TD><TD>1</TD><TD>2</TD></TR>"
    assert reason_of(read_notice(_notice(row, preface=preface))) is expected


def test_unreadable_report_is_kept_with_the_problem(tmp_path: Path) -> None:
    raw = _raw(tmp_path, "1", "2", "오기")
    broken = raw / "xbrl" / f"{BEFORE}_11011.zip"
    _report(broken, FactSpec("ifrs-full:Assets", "숫자 아님"))
    (row,) = build_rows([_collected()], raw)
    assert row["kind"] is None
    assert "숫자" in row["problem"]


@pytest.mark.parametrize(
    ("before", "after", "reason", "expected"),
    [
        ("5000000", "5000000", Reason.CLERICAL, Kind.UNCHANGED),
        ("0", "5000000", Reason.CLERICAL, Kind.STRUCTURE),
        ("5000000", "8000000", Reason.CLERICAL, Kind.CLERICAL),
        ("5000000", "8000000", Reason.RESTATEMENT, Kind.RESTATED),
        ("5000000", "8000000", Reason.POLICY, Kind.POLICY),
        ("5000000", "8000000", Reason.AUDIT, Kind.UNCLEAR),
        ("5000000", "8000000", Reason.REISSUE, Kind.UNCLEAR),
        ("5000000", "8000000", Reason.GENERAL, Kind.UNCLEAR),
        ("5000000", "8000000", Reason.UNKNOWN, Kind.UNCLEAR),
    ],
)
def test_kind_never_calls_an_unclear_change_an_error(
    tmp_path: Path, before: str, after: str, reason: Reason, expected: Kind
) -> None:
    assert kind_of(_diff(tmp_path, before, after), reason) is expected


def test_pattern_needs_half_of_the_changes(tmp_path: Path) -> None:
    sign = _diff(tmp_path, "5000000", "-5000000").changes
    unit = _diff(tmp_path, "5000000", "5000000000").changes
    amount = _diff(tmp_path, "5000000", "8000000").changes
    added = _diff(tmp_path, "0", "8000000").changes
    assert main_pattern([*sign, *amount, *added, *added]) is Pattern.SIGN
    assert main_pattern([*sign, *unit, *amount]) is Pattern.AMOUNT
    assert main_pattern(added) is Pattern.ADDED


def _diff(tmp_path: Path, before: str, after: str) -> PairDiff:
    return compare_reports(
        _report(tmp_path / "a.zip", FactSpec("ifrs-full:Assets", before)),
        _report(tmp_path / "b.zip", FactSpec("ifrs-full:Assets", after)),
    )
