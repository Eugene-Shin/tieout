import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from tests.body_builder import RCEPT_NO, document
from tests.notes_builder import paragraph, table, unit
from tests.statements_builder import DURATION, INSTANT, Tagged, audited, report, tagged
from tests.xbrl_builder import ROOT, write_zip
from worker.parsing.audited import load_audited
from worker.parsing.notes import load_notes
from worker.parsing.statements import load_statements
from worker.verifier.finding import Cause, Finding, Verdict
from worker.verifier.rule import load_rules
from worker.verifier.written_unit import verify_note_units, verify_summary_units

RULES = {rule.id: rule for rule in load_rules(ROOT)}
RULE, SUMMARY = RULES["note-unit"], RULES["summary-unit"]
OK, POSSIBLE, UNKNOWN = Verdict.CONSISTENT, Verdict.POSSIBLE, Verdict.NOT_VERIFIABLE
type Row = tuple[str, str, str]
DEBT: list[Row] = [
    ("단기차입금", "7,253,791,604", "8,512,340,217"),
    ("리스부채", "610,250,331", "512,340,118"),
    ("부채총계", "7,864,041,935", "9,024,680,335"),
]
HEADER = ("구분", "당기말", "전기말")
FEW = "본문과 같은 숫자가 적어 단위를 가릴 수 없음"


def _verify(
    tmp_path: Path,
    note: Sequence[Sequence[str]],
    note_unit: str = "원",
    *,
    header: Sequence[str] = HEADER,
    statement: Sequence[Sequence[str]] = DEBT,
    statement_unit: str = "원",
    audit: Sequence[Sequence[str]] = DEBT,
    terms: Sequence[str] = INSTANT,
) -> tuple[Finding, ...]:
    rows = [Tagged(label, f"dart_{i}", amounts) for i, (label, *amounts) in enumerate(statement)]
    share = Tagged("기본주당이익", "dart_E", ("1,234,567", "7,654,321"))
    income = tagged("IS_S", share, terms=DURATION)
    equity = tagged("EF_S", Tagged("기초", "dart_B", ("9,876,543",)), columns=("자본금",))
    path = write_zip(
        tmp_path / "f.zip",
        {
            f"{RCEPT_NO}.xml": document(
                tagged("BS_S", *rows, terms=terms, unit_name=statement_unit),
                income if terms is INSTANT else "",
                equity,
                "<TITLE>5. 재무제표 주석</TITLE>",
                paragraph("1. 차입금"),
                unit(note_unit),
                table([header], *note),
            ),
            f"{RCEPT_NO}_00760.xml": report(
                audited("재무상태표", *((r[0], "", *r[1:]) for r in audit))
            ),
        },
    )
    found = verify_note_units(RULE, load_notes(path), load_statements(path), load_audited(path))
    # 연결 주석은 없다.
    return tuple(f for f in found if f.scope is None or f.scope == "별도")


@pytest.mark.parametrize("case", ["valid", "violation"])
def test_rule_cases(tmp_path: Path, case: str) -> None:
    found = json.loads((ROOT / getattr(RULE.tests, case)).read_text(encoding="utf-8"))
    findings = _verify(tmp_path, found["note"], found["note_unit"], statement=found["statement"])
    result = [[f.total_label, str(f.period and f.period.end), f.verdict] for f in findings]
    assert result == found["expected"]


def test_finding_points_at_the_note_and_the_statement(tmp_path: Path) -> None:
    (found,) = _verify(tmp_path, DEBT[:2], "천원")
    assert (found.verdict, found.cause) == (POSSIBLE, Cause.UNIT)
    assert "표의 단위는 천원인데 본문과 같은 숫자 4개가 원 단위여야 맞음" in found.reason
    assert found.statement == "본문과 주석 1 - 별도"
    assert [e.label for e in found.evidence] == [
        "단기차입금",
        "본문 단기차입금",
        "단기차입금",
        "리스부채",
        "리스부채",
    ]
    assert found.recalculation is not None
    assert found.recalculation.expression == "본문 단기차입금 = 7,253,791,604"


def test_rounded_or_cut_amounts_match_in_a_larger_unit(tmp_path: Path) -> None:
    """천원으로 줄이면서 반올림한 표도, 버린 표도 있다."""
    note = [("차입금", "7,253,792", "8,512,340"), ("리스", "610,250", "1")]
    (found,) = _verify(tmp_path, note, "천원")
    assert found.verdict is OK
    (wrong,) = _verify(tmp_path, note, "원")
    assert "천원 단위여야 맞음" in wrong.reason


def test_spaced_unit_is_read(tmp_path: Path) -> None:
    (found,) = _verify(tmp_path, [("차입금", "7,253,792", "8,512,340")], "천 원")
    assert found.verdict is OK


@pytest.mark.parametrize(
    ("note", "note_unit", "header"),
    [
        # 숫자 하나는 우연일 수 있다. 같은 숫자가 되풀이되어도 하나다.
        ([("차입금", "7,253,791,604", "7,253,791,604")], "천원", HEADER),
        # 적힌 단위로 맞는 숫자가 하나라도 있으면 지적하지 않는다.
        (
            [("차입금", "7,253,791,604", "8,512,340,217"), ("총계", "7,864,042", "-")],
            "천원",
            HEADER,
        ),
        # 금액이 아닌 열이 섞인 표, 행이나 열에 단위를 따로 적은 표.
        (DEBT, "천원, 주", HEADER),
        ([(f"{name}(단위: 원)", a, b) for name, a, b in DEBT], "천원", HEADER),
        (DEBT, "천원", ("구분", "당기말(원)", "전기말(원)")),
        # 주당이익과 자본변동표의 숫자는 쓰지 않는다.
        ([("이익", "1,234,567", "7,654,321"), ("자본", "9,876,543", "-")], "천원", HEADER),
    ],
)
def test_tables_that_cannot_be_judged(
    tmp_path: Path, note: Sequence[Sequence[str]], note_unit: str, header: Sequence[str]
) -> None:
    (found,) = _verify(tmp_path, note, note_unit, header=header)
    assert (found.verdict, found.reason, found.total_label) == (UNKNOWN, FEW, "주석 표 1개")


def test_profit_of_the_owners_is_used(tmp_path: Path) -> None:
    """주당이익을 계산하는 주석에는 지배주주의 당기순이익이 첫 줄에 있다."""
    profit = [("지배주주당기순이익", "7,253,791,604", "8,512,340,217")]
    (found,) = _verify(tmp_path, profit, "천원", statement=profit, audit=profit)
    assert (found.verdict, found.cause) == (POSSIBLE, Cause.UNIT)


def test_unread_note_tables_are_counted(tmp_path: Path) -> None:
    (found,) = _verify(tmp_path, DEBT, "USD")
    assert (found.total_label, found.reason) == ("주석 표 1개", "금액 단위를 알 수 없음: USD")


@pytest.mark.parametrize(("note", "unit"), [(DEBT, "USD"), (DEBT, "천원, 주")])
def test_unread_note_tables_are_listed(
    tmp_path: Path, note: Sequence[Sequence[str]], unit: str
) -> None:
    (found,) = _verify(tmp_path, note, unit)
    (table,) = found.tables
    assert table.label.startswith("주석 1")
    assert table.location.line > 0


def test_wrong_unit_of_the_statement_is_not_blamed_on_the_notes(tmp_path: Path) -> None:
    (found,) = _verify(tmp_path, DEBT, statement_unit="천원")
    assert found.reason == "본문 재무제표의 단위가 감사보고서와 달라 비교하지 않음"


def test_periods_and_documents_the_rule_cannot_use(tmp_path: Path) -> None:
    old = ("제 25 기 2022.12.31 현재", "제 24 기 2021.12.31 현재")
    (found,) = _verify(tmp_path, DEBT, terms=old)
    assert found.reason == "규칙의 유효기간 밖"
    (found,) = _verify(tmp_path, DEBT, statement_unit="USD", terms=old)
    assert found.reason == "본문의 재무제표를 읽지 못함"
    (found,) = verify_note_units(RULE, None, None, None)
    assert found.reason == "공시 원본이 없어 비교하지 않음"


# ── 요약재무정보 ──────────────────────────────────────────


def _summary(
    tmp_path: Path,
    *blocks: str,
    statement: Sequence[Sequence[str]] = DEBT,
    statement_unit: str = "원",
) -> tuple[Finding, ...]:
    rows = [Tagged(label, f"dart_{i}", amounts) for i, (label, *amounts) in enumerate(statement)]
    path = write_zip(
        tmp_path / "s.zip",
        {
            f"{RCEPT_NO}.xml": document(
                "<TITLE>1. 요약재무정보</TITLE>",
                *blocks,
                "<TITLE>2. 재무제표</TITLE>",
                tagged("BS_S", *rows, unit_name=statement_unit),
            ),
            f"{RCEPT_NO}_00760.xml": report(
                audited("재무상태표", *((r[0], "", *r[1:]) for r in statement))
            ),
        },
    )
    return verify_summary_units(
        SUMMARY, load_notes(path), load_statements(path), load_audited(path)
    )


@pytest.mark.parametrize("case", ["valid", "violation"])
def test_summary_rule_cases(tmp_path: Path, case: str) -> None:
    found = json.loads((ROOT / getattr(SUMMARY.tests, case)).read_text(encoding="utf-8"))
    blocks = (unit(found["summary_unit"]), table([HEADER], *found["summary"]))
    findings = _summary(tmp_path, *blocks, statement=found["statement"])
    result = [[f.total_label, str(f.period and f.period.end), f.verdict] for f in findings]
    assert result == found["expected"]


def test_summary_finding_has_no_scope(tmp_path: Path) -> None:
    (found,) = _summary(tmp_path, unit("백만원"), table([HEADER], *DEBT))
    assert (found.statement, found.scope, found.cause) == (
        "본문과 요약재무정보",
        None,
        Cause.UNIT,
    )


def test_summary_needs_three_equal_amounts(tmp_path: Path) -> None:
    (found,) = _summary(tmp_path, unit("천원"), table([HEADER], DEBT[0]))
    assert (found.verdict, found.total_label) == (UNKNOWN, "요약재무정보 표 1개")


def test_summary_that_cannot_be_compared(tmp_path: Path) -> None:
    (found,) = _summary(tmp_path, paragraph("소규모기업에 해당하여 기재를 생략합니다."))
    assert found.reason == "요약재무정보의 표가 없음. 소규모기업은 생략할 수 있음"
    (found,) = _summary(tmp_path, unit("원"), table([HEADER], *DEBT), statement_unit="천원")
    assert found.reason == "본문 재무제표의 단위가 감사보고서와 달라 비교하지 않음"
    (found,) = verify_summary_units(SUMMARY, None, None, None)
    assert found.reason == "공시 원본이 없어 비교하지 않음"
