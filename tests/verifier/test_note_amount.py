import json
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path

import pytest

from tests.notes_builder import build_notes, paragraph, table, unit
from tests.xbrl_builder import ROOT, SEPARATE, FactSpec, RelationSpec, ReportSpec, build, load_case
from worker.parsing.notes import load_notes
from worker.parsing.xbrl import load_report
from worker.verifier.finding import Finding, Verdict
from worker.verifier.note_amount import DISCONTINUED, verify_note_amounts
from worker.verifier.rule import Rule, load_rules

INVENTORIES, RECEIVABLES, TAX = (
    "ifrs-full_Inventories",
    "ifrs-full_TradeReceivables",
    "ifrs-full_IncomeTaxExpenseContinuingOperations",
)
ROLE = "http://example.com/role/D210005"
LABELS = {
    INVENTORIES: "유동재고자산",
    RECEIVABLES: "매출채권",
    TAX: "법인세비용",
    DISCONTINUED: "중단영업이익",
}
HEADER = [("구분", "당기말", "전기말")]
HEADING = paragraph("1. 재고자산")
YEAR = {"2025": "2025-01-01~2025-12-31", "2024": "2024-01-01~2024-12-31"}


@pytest.fixture
def rule() -> Rule:
    (found,) = [r for r in load_rules(ROOT) if r.id == "note-amount"]
    return found


def _facts(concept: str, *values: str, decimals: str = "0") -> list[FactSpec]:
    """당기말부터 한 해씩 앞선 값."""
    return [
        FactSpec(concept, value, decimals, SEPARATE, f"{2025 - n}-12-31")
        for n, value in enumerate(values)
    ]


def _yearly(concept: str, current: str, prior: str) -> list[FactSpec]:
    return [
        FactSpec(concept, current, "0", SEPARATE, YEAR["2025"]),
        FactSpec(concept, prior, "0", SEPARATE, YEAR["2024"]),
    ]


def _verify(
    tmp_path: Path, rule: Rule, facts: Sequence[FactSpec], *blocks: str
) -> tuple[Finding, ...]:
    spec = ReportSpec(
        facts,
        [RelationSpec("ifrs-full_Total", {f.concept: "1" for f in facts}, ROLE)],
        roles={ROLE: "[D210005] 재무상태표 - 별도 | Statement"},
        labels=LABELS,
    )
    report = load_report(build(tmp_path / "r.zip", spec))
    notes = load_notes(build_notes(tmp_path / "b.zip", *blocks))
    return verify_note_amounts(report, rule, notes)


def _verdicts(findings: Sequence[Finding]) -> list[tuple[str, Verdict]]:
    return [(str(finding.period), finding.verdict) for finding in findings]


CURRENT, PRIOR, EARLIER = "2025-12-31", "2024-12-31", "2023-12-31"
INVENTORY_FACTS = _facts(INVENTORIES, "900000", "700000")
MATCHING = [(CURRENT, Verdict.CONSISTENT), (PRIOR, Verdict.CONSISTENT)]


@pytest.mark.parametrize("case", ["valid", "violation"])
def test_rule_cases(tmp_path: Path, rule: Rule, case: str) -> None:
    path = getattr(rule.tests, case)
    spec, expected = load_case(path)
    note = json.loads((ROOT / path).read_text(encoding="utf-8"))["note"]
    facts = [FactSpec(f.concept, f.value, "0", SEPARATE, f.period) for f in spec.facts]
    findings = _verify(
        tmp_path,
        rule,
        facts,
        paragraph(f"1. {note['heading'].partition('. ')[2]}"),
        unit(),
        table([note["header"]], *note["rows"]),
    )
    assert {str(f.period): f.verdict.value for f in findings} == expected


def test_mismatch_carries_everything_needed_to_recheck(tmp_path: Path, rule: Rule) -> None:
    grid = table(HEADER, ("제품", "990,000", "700,000"), ("합계", "990,000", "700,000"))
    found = _verify(tmp_path, rule, INVENTORY_FACTS, HEADING, unit(), grid)
    (finding,) = [f for f in found if f.verdict is Verdict.POSSIBLE]
    assert str(finding.period) == CURRENT
    assert finding.total_label == "유동재고자산"
    result = finding.recalculation
    assert result is not None
    assert [result.reported, result.computed, result.difference] == [900_000, 990_000, -90_000]
    assert result.expression == "주석 1 합계 / 당기말 = 990,000"
    body, note = finding.evidence
    assert body.location.file.endswith(".xbrl")
    assert note.location.file.endswith(".xml")
    assert note.location.line > 0


def test_amounts_that_never_match_are_not_linked(tmp_path: Path, rule: Rule) -> None:
    # 두 기간이 모두 다르면 다른 범위의 표일 수 있어 불일치라고 하지 않는다.
    grid = table(HEADER, ("합계", "990,000", "770,000"))
    (finding,) = _verify(tmp_path, rule, INVENTORY_FACTS, HEADING, unit(), grid)
    assert finding.verdict is Verdict.NOT_VERIFIABLE


def test_total_of_another_note_is_not_compared(tmp_path: Path, rule: Rule) -> None:
    grid = table(HEADER, ("합계", "990,000", "700,000"))
    blocks = (paragraph("1. 재고자산평가손실"), unit(), grid)
    (finding,) = _verify(tmp_path, rule, INVENTORY_FACTS, *blocks)
    assert finding.verdict is Verdict.NOT_VERIFIABLE


def test_uses_carrying_amount_columns_only(tmp_path: Path, rule: Rule) -> None:
    header = [
        (('ROWSPAN="2"', "구분"), ('COLSPAN="2"', "당기말"), ('COLSPAN="2"', "전기말")),
        ("취득원가", "장부금액", "취득원가", "장부금액"),
    ]
    grid = table(header, ("합계", "950,000", "900,000", "700,000", "700,000"))
    assert _verdicts(_verify(tmp_path, rule, INVENTORY_FACTS, HEADING, unit(), grid)) == MATCHING


def test_joins_current_and_prior_tables(tmp_path: Path, rule: Rule) -> None:
    header = [("구분", "장부금액")]
    found = _verify(
        tmp_path,
        rule,
        INVENTORY_FACTS,
        HEADING,
        paragraph("(당기말)"),
        unit(),
        table(header, ("합계", "990,000")),
        paragraph("(전기말)"),
        unit(),
        table(header, ("합계", "700,000")),
    )
    assert _verdicts(found) == [(PRIOR, Verdict.CONSISTENT), (CURRENT, Verdict.POSSIBLE)]


def test_reads_opening_and_closing_balances(tmp_path: Path, rule: Rule) -> None:
    grid = table(
        [("구분", "제품", "합계")], ("기초", "1,000", "700,000"), ("기말", "2,000", "900,000")
    )
    blocks = (HEADING, paragraph("다음과 같습니다.① 당기"), unit(), grid)
    assert _verdicts(_verify(tmp_path, rule, INVENTORY_FACTS, *blocks)) == MATCHING


@pytest.mark.parametrize(
    ("caption", "grid"),
    [
        # 기간 표시가 없음.
        ("내역은 다음과 같습니다.", table([("구분", "장부금액")], ("합계", "900,000"))),
        # `(전기)` 표의 머리글에 당기말이라고 적음.
        ("(전기)", table([("구분", "당기말")], ("합계", "900,000"))),
        # 행과 열의 기간이 다름.
        (
            "내역은 다음과 같습니다.",
            table(HEADER, ("합계", "1,000", "2,000"), ("전기말", "900,000", "1")),
        ),
        # 행과 열에 기초와 기말이 함께 있음.
        ("(당기)", table([("구분", "기초")], ("기말", "900,000"))),
    ],
)
def test_unclear_period_is_not_guessed(tmp_path: Path, rule: Rule, caption: str, grid: str) -> None:
    blocks = (HEADING, paragraph(caption), unit(), grid)
    (finding,) = _verify(tmp_path, rule, INVENTORY_FACTS, *blocks)
    assert finding.verdict is Verdict.NOT_VERIFIABLE


def test_rounding_of_added_lines_is_allowed(tmp_path: Path, rule: Rule) -> None:
    facts = _facts(INVENTORIES, "900000000", "700000000")
    rows = [("제품", "1,000", "1,000"), ("원재료", "1,000", "1,000")]
    # 천원 단위 세 줄이면 반올림이 2천원까지 쌓일 수 있다.
    close = table(HEADER, *rows, ("합계", "900,002", "700,000"))
    assert _verdicts(_verify(tmp_path, rule, facts, HEADING, unit("천원"), close)) == MATCHING
    far = table(HEADER, *rows, ("합계", "900,003", "700,000"))
    found = _verify(tmp_path, rule, facts, HEADING, unit("천원"), far)
    assert (CURRENT, Verdict.POSSIBLE) in _verdicts(found)


def test_sign_is_ignored(tmp_path: Path, rule: Rule) -> None:
    facts = _facts(INVENTORIES, "-900000", "700000")
    grid = table(HEADER, ("합계", "900,000", "(700,000)"))
    assert _verdicts(_verify(tmp_path, rule, facts, HEADING, unit(), grid)) == MATCHING


@pytest.mark.parametrize(
    ("others", "rows"),
    [
        # 다른 본문 항목의 금액.
        (("990000", "1"), [("합계", "990,000", "700,000")]),
        # 다른 본문 항목을 더한 금액.
        (("90000", "1"), [("합계", "990,000", "700,000")]),
        # 표의 다른 줄을 더한 금액.
        ((), [("비유동", "90,000", "-"), ("합계", "990,000", "700,000")]),
        # 본문 금액이 같은 표의 다른 줄에 있음.
        ((), [("재고", "900,000", "600,000"), ("합계", "990,000", "700,000")]),
    ],
)
def test_wider_scope_is_not_a_mismatch(
    tmp_path: Path, rule: Rule, others: tuple[str, ...], rows: list[tuple[str, ...]]
) -> None:
    facts = [*INVENTORY_FACTS, *_facts(RECEIVABLES, *others)]
    found = _verify(tmp_path, rule, facts, HEADING, unit(), table(HEADER, *rows))
    found = tuple(f for f in found if f.total_concept == INVENTORIES)
    assert _verdicts(found) == [(PRIOR, Verdict.CONSISTENT)]


def test_note_split_into_tables_is_not_a_mismatch(tmp_path: Path, rule: Rule) -> None:
    # 전기에는 제품만 있었고 당기에는 원재료가 생겼다. 더하면 본문 금액이다.
    blocks = [HEADING, unit(), table(HEADER, ("장부금액", "600,000", "700,000"))]
    blocks += [paragraph("원재료"), unit(), table(HEADER, ("장부금액", "300,000", "-"))]
    assert _verdicts(_verify(tmp_path, rule, INVENTORY_FACTS, *blocks)) == [
        (PRIOR, Verdict.CONSISTENT)
    ]


def _doubts(findings: Sequence[Finding]) -> list[str]:
    return [f.reason for f in findings if f.verdict is Verdict.REVIEW]


def test_other_notes_are_left_for_review(tmp_path: Path, rule: Rule) -> None:
    grid = table(HEADER, ("재고자산", "990,000", "700,000"))
    blocks = (paragraph("1. 위험관리"), unit(), grid, paragraph("(2) 요약"), unit(), grid)
    found = _verify(tmp_path, rule, INVENTORY_FACTS, *blocks)
    # 같은 금액이 되풀이되어도 한 번만 남긴다.
    (reason,) = _doubts(found)
    assert "다른 항목을 설명하는 주석" in reason


def test_reads_the_item_from_a_column(tmp_path: Path, rule: Rule) -> None:
    header = [("구분", "매출채권", "재고자산")]
    rows = [("당기말", "1,000", "900,000"), ("전기말", "2,000", "700,000")]
    blocks = (paragraph("1. 담보"), unit(), table(header, *rows))
    assert _verdicts(_verify(tmp_path, rule, INVENTORY_FACTS, *blocks)) == MATCHING


def test_body_amount_in_another_table_is_left_for_review(tmp_path: Path, rule: Rule) -> None:
    blocks = [HEADING, unit(), table(HEADER, ("합계", "900,000", "700,000"))]
    blocks += [
        paragraph("(2) 제품"),
        unit(),
        table([("종류", "당기말", "전기말")], ("합계", "150,000", "700,000")),
    ]
    (reason,) = _doubts(_verify(tmp_path, rule, INVENTORY_FACTS, *blocks))
    assert "다른 주석 표에 있어" in reason


def test_earlier_period_is_left_for_review(tmp_path: Path, rule: Rule) -> None:
    facts = _facts(INVENTORIES, "900000", "700000", "500000")
    grid = table([("구분", "합계")], ("기초", "550,000"), ("기말", "700,000"))
    (reason,) = _doubts(_verify(tmp_path, rule, facts, HEADING, paragraph("(전기)"), unit(), grid))
    assert "앞선 기간" in reason


@pytest.mark.parametrize(
    ("discontinued", "verdict"),
    [([], Verdict.POSSIBLE), (_yearly(DISCONTINUED, "77", "1"), Verdict.REVIEW)],
)
def test_discontinued_operations_change_the_scope(
    tmp_path: Path, rule: Rule, discontinued: list[FactSpec], verdict: Verdict
) -> None:
    facts = [*_yearly(TAX, "900000", "700000"), *discontinued]
    header = [("구분", "당기", "전기")]
    # 손익 항목에는 기초 금액이 없다.
    grid = table(header, ("기초", "800,000", "700,000"), ("법인세비용", "990,000", "700,000"))
    found = _verify(tmp_path, rule, facts, paragraph("1. 법인세비용"), unit(), grid)
    assert (YEAR["2025"], verdict) in _verdicts([f for f in found if f.total_concept == TAX])


def test_skips_amounts_that_cannot_be_compared(tmp_path: Path, rule: Rule) -> None:
    facts = [
        *INVENTORY_FACTS,
        # 분기말 잔액, 한 해보다 짧은 기간, 정밀도가 없는 값, 원화가 아닌 값.
        FactSpec(RECEIVABLES, "1", "0", SEPARATE, "2025-09-30"),
        FactSpec(TAX, "1", "0", SEPARATE, "2025-07-01~2025-12-31"),
        FactSpec("ifrs-full_Provisions", "1", None, SEPARATE),
        FactSpec("ifrs-full_Shares", "1", "0", SEPARATE, unit="shares"),
    ]
    grid = table(HEADER, ("합계", "900,000", "700,000"))
    found = _verify(tmp_path, rule, facts, HEADING, unit(), grid)
    assert {f.total_concept for f in found} == {INVENTORIES}


@pytest.mark.parametrize(
    ("blocks", "reason"),
    [
        (['<TABLE-GROUP ACLASS="{XBRL}NT_S_D810005">'], "상세 태깅"),
        ([paragraph("1. 재고자산")], "금액 표를 찾지 못함"),
    ],
)
def test_filing_without_readable_notes(
    tmp_path: Path, rule: Rule, blocks: list[str], reason: str
) -> None:
    (finding,) = _verify(tmp_path, rule, INVENTORY_FACTS, *blocks)
    assert finding.verdict is Verdict.NOT_VERIFIABLE
    assert reason in finding.reason


def test_needs_the_filing_body(tmp_path: Path, rule: Rule) -> None:
    facts = _facts(INVENTORIES, "1")
    spec = ReportSpec(
        facts,
        [RelationSpec("a_Total", {INVENTORIES: "1"}, ROLE)],
        roles={ROLE: "재무상태표 - 별도"},
    )
    report = load_report(build(tmp_path / "r.zip", spec))
    (finding,) = verify_note_amounts(report, rule, None)
    assert "공시 본문이 없어" in finding.reason
    expired = rule.model_copy(update={"valid_to": rule.valid_from})
    (finding,) = verify_note_amounts(report, expired, None)
    assert finding.reason == "규칙의 유효기간 밖"


def test_values_are_positive_sizes(tmp_path: Path, rule: Rule) -> None:
    grid = table(HEADER, ("합계", "(900,000)", "700,000"))
    finding = _verify(tmp_path, rule, INVENTORY_FACTS, HEADING, unit(), grid)[0]
    assert finding.evidence[1].value == Decimal(900_000)
