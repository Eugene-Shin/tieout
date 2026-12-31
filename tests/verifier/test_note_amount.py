import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from tests.notes_builder import build_notes, paragraph, statement, table, unit
from tests.xbrl_builder import ROOT, SEPARATE, FactSpec, RelationSpec, ReportSpec, build, load_case
from worker.normalize.schema import normalize
from worker.normalize.taxonomy import load_taxonomies
from worker.parsing.model import Scope
from worker.parsing.notes import load_notes
from worker.parsing.xbrl import load_report
from worker.verifier.finding import Cause, Finding, Verdict
from worker.verifier.note_amount import (
    DISCONTINUED,
    comparable_tables,
    read_amounts,
    verify_note_amounts,
)
from worker.verifier.rule import Check, Rule, load_rules

INVENTORIES, RECEIVABLES, TAX = (
    "ifrs-full_Inventories",
    "ifrs-full_TradeReceivables",
    "ifrs-full_IncomeTaxExpenseContinuingOperations",
)
FINANCE_COSTS, OTHER_ASSETS, PRETAX, REVENUE = (
    "ifrs-full_FinanceCosts",
    "ifrs-full_OtherCurrentAssets",
    "ifrs-full_ProfitLossBeforeTax",
    "ifrs-full_Revenue",
)
OTHER_NONCURRENT = "ifrs-full_OtherNoncurrentAssets"
ROLE = "http://example.com/role/D210005"
LABELS = {
    INVENTORIES: "유동재고자산",
    RECEIVABLES: "매출채권",
    TAX: "법인세비용",
    DISCONTINUED: "중단영업이익",
    FINANCE_COSTS: "금융원가",
    OTHER_ASSETS: "기타유동자산",
    OTHER_NONCURRENT: "기타비유동자산",
    PRETAX: "법인세비용차감전순이익(손실)",
    REVENUE: "수익(매출액)",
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
    tmp_path: Path,
    rule: Rule,
    facts: Sequence[FactSpec],
    *blocks: str,
    role: str = "[D210005] 재무상태표 - 별도 | Statement",
) -> tuple[Finding, ...]:
    spec = ReportSpec(
        facts,
        [RelationSpec("ifrs-full_Total", {f.concept: "1" for f in facts}, ROLE)],
        roles={ROLE: role},
        labels=LABELS,
    )
    report = load_report(build(tmp_path / "r.zip", spec))
    if not any("TABLE-GROUP" in block for block in blocks):
        blocks = (statement(facts), *blocks)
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
    found = _verify(tmp_path, rule, facts, HEADING, unit(), grid)
    assert _verdicts(found) == MATCHING
    # 비교는 크기로 하고, 원문의 부호는 따로 남긴다.
    notes = [finding.evidence[1] for finding in found]
    assert [(note.value, note.printed) for note in notes] == [
        (Decimal(900_000), Decimal(900_000)),
        (Decimal(700_000), Decimal(-700_000)),
    ]


def test_tells_the_note_and_the_place_of_the_amount(tmp_path: Path, rule: Rule) -> None:
    grid = table(HEADER, ("합계", "900,000", "700,000"))
    blocks = [statement(INVENTORY_FACTS), HEADING, unit(), grid]
    notes = load_notes(build_notes(tmp_path / "b.zip", *blocks))
    (read,) = comparable_tables(notes, rule, Scope.SEPARATE)
    amount = next(read_amounts(read, date(2025, 12, 31)))
    assert amount.path == ("주석 1. 재고자산", "합계", "당기말")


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


@pytest.mark.parametrize(
    "role",
    [
        # 2022 사업연도까지의 공식 이름은 영어뿐이다.
        "[D210005] Statement of financial position - Separate financial statements",
        "[D431415] Statement of comprehensive income - Separate financial statements",
        "[DX220005] 재무상태표, 기타 - 별도 | Statement of Financial Position, Others",
    ],
)
def test_finds_the_statements_by_role_number(tmp_path: Path, rule: Rule, role: str) -> None:
    grid = table(HEADER, ("합계", "900,000", "700,000"))
    found = _verify(tmp_path, rule, INVENTORY_FACTS, HEADING, unit(), grid, role=role)
    assert _verdicts(found) == MATCHING


@pytest.mark.parametrize(
    ("role", "currency", "reason"),
    [
        ("[D520005] 현금흐름표 - 별도", "KRW", "XBRL에서 재무상태표와 손익계산서를 찾지 못함"),
        ("[D210005] 재무상태표 - 별도", "USD", "XBRL에 비교할 수 있는 원화 금액이 없음"),
    ],
)
def test_statement_without_items_is_reported(
    tmp_path: Path, rule: Rule, role: str, currency: str, reason: str
) -> None:
    facts = [replace(fact, unit=currency) for fact in INVENTORY_FACTS]
    grid = table(HEADER, ("합계", "900,000", "700,000"))
    (finding,) = _verify(tmp_path, rule, facts, HEADING, unit(), grid, role=role)
    assert (finding.verdict, finding.reason) == (Verdict.NOT_VERIFIABLE, reason)
    assert finding.scope is Scope.SEPARATE


def test_needs_the_filing_body(tmp_path: Path, rule: Rule) -> None:
    facts = _facts(INVENTORIES, "1")
    spec = ReportSpec(
        facts,
        [RelationSpec("a_Total", {INVENTORIES: "1"}, ROLE)],
        roles={ROLE: "[D210005] 재무상태표 - 별도"},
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


COST_FACTS = _yearly(FINANCE_COSTS, "900000", "700000")
YEARLY_HEADER = [("구분", "당기", "전기")]
YEARLY_MATCHING = [
    ("2025-01-01~2025-12-31", Verdict.CONSISTENT),
    ("2024-01-01~2024-12-31", Verdict.CONSISTENT),
]
TOTALS = table(YEARLY_HEADER, ("이자비용", "1,000", "2,000"), ("합계", "900,000", "700,000"))


@pytest.mark.parametrize(
    "caption",
    [
        "(2) 당기와 전기 중 금융원가의 내역은 다음과 같습니다.",
        "당기와 전기의 금융원가 상세내역은 다음과 같습니다.",
        "20-2. 금융원가",
        "&lt;금융원가&gt;",
        "다음과 같습니다.20.2 당기 및 전기 중 금융원가의 구성내역은 다음과 같습니다.",
    ],
)
def test_caption_names_the_item(tmp_path: Path, rule: Rule, caption: str) -> None:
    blocks = (paragraph("1. 금융수익 및 금융원가"), paragraph(caption), unit(), TOTALS)
    assert _verdicts(_verify(tmp_path, rule, COST_FACTS, *blocks)) == YEARLY_MATCHING


@pytest.mark.parametrize(
    "caption",
    [
        "당기와 전기 중 금융수익 및 금융원가의 내역은 다음과 같습니다.",
        "당기와 전기 중 기타금융원가의 내역은 다음과 같습니다.",
        "당기와 전기 중 금융원가 차감 전 손익은 다음과 같습니다.",
        "금융수익의 내역은 다음과 같습니다.",
    ],
)
def test_caption_of_something_else_is_not_linked(tmp_path: Path, rule: Rule, caption: str) -> None:
    blocks = (paragraph("1. 금융수익 및 금융원가"), paragraph(caption), unit(), TOTALS)
    (finding,) = _verify(tmp_path, rule, COST_FACTS, *blocks)
    assert finding.verdict is Verdict.NOT_VERIFIABLE


def test_mismatch_under_a_caption(tmp_path: Path, rule: Rule) -> None:
    # 당기와 전기를 표 두 개로 나누면 설명은 첫 표 앞에만 있다.
    header = [("구분", "금액")]
    found = _verify(
        tmp_path,
        rule,
        COST_FACTS,
        paragraph("1. 금융수익 및 금융원가"),
        paragraph("(2) 당기와 전기 중 금융원가의 내역은 다음과 같습니다."),
        paragraph("(당기)"),
        unit(),
        table(header, ("합계", "990,000")),
        paragraph("(전기)"),
        unit(),
        table(header, ("합계", "700,000")),
    )
    assert [v for _, v in _verdicts(found)] == [Verdict.CONSISTENT, Verdict.POSSIBLE]


def test_section_rows_name_the_item(tmp_path: Path, rule: Rule) -> None:
    grid = table(
        YEARLY_HEADER,
        ("금융수익 :", "", ""),
        ("이자수익", "3,000", "4,000"),
        ("소 계", "3,000", "4,000"),
        ("(2) 금융원가 :", "", ""),
        ("이자비용", "990,000", "700,000"),
        ("소 계", "990,000", "700,000"),
        ("합계", "987,000", "696,000"),
    )
    blocks = (paragraph("1. 금융수익 및 금융원가"), unit(), grid)
    assert [v for _, v in _verdicts(_verify(tmp_path, rule, COST_FACTS, *blocks))] == [
        Verdict.CONSISTENT,
        Verdict.POSSIBLE,
    ]


def test_only_the_first_total_belongs_to_a_section(tmp_path: Path, rule: Rule) -> None:
    grid = table(
        YEARLY_HEADER,
        ("금융원가", "", ""),
        ("이자비용", "1,000", "2,000"),
        ("소계", "1,000", "2,000"),
        ("합계", "900,000", "700,000"),
    )
    blocks = (paragraph("1. 금융수익 및 금융원가"), unit(), grid)
    (finding,) = _verify(tmp_path, rule, COST_FACTS, *blocks)
    assert finding.verdict is Verdict.NOT_VERIFIABLE


@pytest.mark.parametrize("name", ["금융원가 합계", "금융원가 계", "2. 금융원가 소계"])
def test_total_row_with_the_item_name(tmp_path: Path, rule: Rule, name: str) -> None:
    grid = table(YEARLY_HEADER, (name, "990,000", "700,000"))
    blocks = (paragraph("1. 금융수익 및 금융원가"), unit(), grid)
    verdicts = [v for _, v in _verdicts(_verify(tmp_path, rule, COST_FACTS, *blocks))]
    assert verdicts == [Verdict.CONSISTENT, Verdict.POSSIBLE]


def test_reads_current_and_noncurrent_columns(tmp_path: Path, rule: Rule) -> None:
    header = [
        (('ROWSPAN="2"', "구분"), ('COLSPAN="2"', "당기말"), ('COLSPAN="2"', "전기말")),
        ("유 동", "비유동", "유 동", "비유동"),
    ]
    facts = _facts(OTHER_ASSETS, "900000", "700000")
    heading = paragraph("1. 기타자산")
    grid = table(header, ("합계", "990,000", "5,000", "700,000", "6,000"))
    assert _verdicts(_verify(tmp_path, rule, facts, heading, unit(), grid)) == [
        (PRIOR, Verdict.CONSISTENT),
        (CURRENT, Verdict.POSSIBLE),
    ]
    other = table(header, ("합계", "5,000", "900,000", "6,000", "700,000"))
    (finding,) = _verify(tmp_path, rule, facts, heading, unit(), other)
    assert finding.verdict is Verdict.NOT_VERIFIABLE


def test_uses_the_name_printed_in_thestatement(tmp_path: Path, rule: Rule) -> None:
    # 회사는 표준 항목 "금융원가"를 본문에 "금융비용"으로 적었다.
    body = statement(COST_FACTS, "Ⅴ. 금융비용 (주21)")
    blocks = (body, paragraph("1. 금융비용"), unit(), TOTALS)
    assert _verdicts(_verify(tmp_path, rule, COST_FACTS, *blocks)) == YEARLY_MATCHING


@pytest.mark.parametrize(
    ("concept", "name"),
    [
        (PRETAX, "법인세비용차감전순손실"),
        (PRETAX, "법인세차감전순손익"),
        (REVENUE, "매출액"),
        (REVENUE, "영업수익"),
    ],
)
def test_other_wordings_of_the_same_item(
    tmp_path: Path, rule: Rule, concept: str, name: str
) -> None:
    facts = _yearly(concept, "900000", "700000")
    grid = table(YEARLY_HEADER, (name, "900,000", "700,000"))
    blocks = (paragraph("1. 법인세"), unit(), grid)
    assert _verdicts(_verify(tmp_path, rule, facts, *blocks)) == YEARLY_MATCHING


def test_single_row_table_is_its_own_total(tmp_path: Path, rule: Rule) -> None:
    rows = [("이자비용", "900,000", "700,000")]
    caption = paragraph("당기와 전기 중 금융원가의 내역은 다음과 같습니다.")
    blocks = (paragraph("1. 금융손익"), caption, unit())
    one = _verify(tmp_path, rule, COST_FACTS, *blocks, table(YEARLY_HEADER, *rows))
    assert _verdicts(one) == YEARLY_MATCHING
    rows.append(("외환차손", "1,000", "2,000"))
    (finding,) = _verify(tmp_path, rule, COST_FACTS, *blocks, table(YEARLY_HEADER, *rows))
    assert finding.verdict is Verdict.NOT_VERIFIABLE


def test_statement_that_differs_from_xbrl_is_left_for_review(tmp_path: Path, rule: Rule) -> None:
    # XBRL만 틀렸을 수 있다. 공시 원본의 재무제표와 주석은 서로 맞는다.
    body = statement(_facts(INVENTORIES, "990000", "700000"))
    grid = table(HEADER, ("합계", "990,000", "700,000"))
    found = _verify(tmp_path, rule, INVENTORY_FACTS, body, HEADING, unit(), grid)
    assert (CURRENT, Verdict.REVIEW) in _verdicts(found)
    (reason,) = _doubts(found)
    assert "XBRL" in reason
    assert [f.cause for f in found if f.cause] == [Cause.XBRL_VALUE]


def test_statement_without_item_names_does_not_blame_xbrl(tmp_path: Path, rule: Rule) -> None:
    # 2023 사업연도까지의 본문은 칸에 항목 이름이 없어 XBRL 금액이 맞는지 확인할 수 없다.
    body = statement(INVENTORY_FACTS).replace("ACODE", "X")
    grid = table(HEADER, ("합계", "900,000", "500,000"))
    found = _verify(tmp_path, rule, INVENTORY_FACTS, body, HEADING, unit(), grid)
    assert _verdicts(found) == [(CURRENT, Verdict.CONSISTENT), (PRIOR, Verdict.REVIEW)]
    assert found[1].cause is Cause.COVERAGE
    assert "본문의 재무제표에 이 항목의 XBRL 이름이 없어" in found[1].reason


def test_difference_found_in_another_note_is_left_for_review(tmp_path: Path, rule: Rule) -> None:
    grid = table(HEADER, ("합계", "810,000", "700,000"))
    other = table(HEADER, ("반품재고", "90,000", "1,000"))
    blocks = (HEADING, unit(), grid, paragraph("2. 기타자산"), unit(), other)
    found = _verify(tmp_path, rule, INVENTORY_FACTS, *blocks)
    (reason,) = _doubts(found)
    assert "분류" in reason
    assert [f.cause for f in found if f.cause] == [Cause.COVERAGE]


def test_wording_that_belongs_to_another_item_is_not_used(tmp_path: Path, rule: Rule) -> None:
    # 본문에 "금융비용"이 따로 있으면 "금융원가"의 다른 표현으로 보지 않는다.
    facts = [*COST_FACTS, *_yearly("ifrs-full_InterestExpense", "5000", "6000")]
    body = statement(COST_FACTS, "금융원가") + statement(facts[2:], "금융비용")
    blocks = (body, paragraph("1. 금융비용"), unit(), TOTALS)
    found = _verify(tmp_path, rule, facts, *blocks)
    assert {f.verdict for f in found} == {Verdict.NOT_VERIFIABLE}


def test_narrower_name_only_confirms(tmp_path: Path, rule: Rule) -> None:
    # 고객과의 계약에서 생기는 수익은 매출액과 같을 때가 많지만 임대수익 등이 빠질 수 있다.
    facts = _yearly(REVENUE, "900000", "700000")
    blocks = (paragraph("1. 고객과의 계약에서 생기는 수익"), unit())
    same = table(YEARLY_HEADER, ("합계", "900,000", "700,000"))
    assert _verdicts(_verify(tmp_path, rule, facts, *blocks, same)) == YEARLY_MATCHING
    less = table(YEARLY_HEADER, ("합계", "880,000", "700,000"))
    found = _verify(tmp_path, rule, facts, *blocks, less)
    assert [f.verdict for f in found] == [Verdict.CONSISTENT, Verdict.REVIEW]


def test_splits_one_table_between_current_and_noncurrent_items(tmp_path: Path, rule: Rule) -> None:
    facts = [
        *_facts(OTHER_ASSETS, "900000", "700000"),
        *_facts(OTHER_NONCURRENT, "50000", "60000"),
    ]
    grid = table(
        HEADER,
        ("유동:", "", ""),
        ("합계", "900,000", "700,000"),
        ("비유동:", "", ""),
        ("합계", "50,000", "60,000"),
    )
    found = _verify(tmp_path, rule, facts, paragraph("1. 기타자산"), unit(), grid)
    assert _verdicts(found) == MATCHING * 2


def test_finds_the_printed_item_after_the_concept_is_renamed(tmp_path: Path, rule: Rule) -> None:
    """공시 원본에는 표준화하기 전의 이름이 적혀 있다."""
    old = "dart_OtherCurrentAssets"
    facts = _facts(old, "900000", "700000")
    spec = ReportSpec(
        facts,
        [RelationSpec("ifrs-full_Assets", {old: "1"}, ROLE)],
        roles={ROLE: "[D210005] 재무상태표 - 별도 | Statement"},
        labels={old: "기타유동자산"},
        namespaces={
            "ifrs-full": "http://xbrl.ifrs.org/taxonomy/2019-03-27/ifrs-full",
            "dart": "http://dart.fss.or.kr/taxonomy/2019-10-01/ifrs/dart",
        },
    )
    report = normalize(load_report(build(tmp_path / "r.zip", spec)), load_taxonomies(ROOT)).report
    grid = table(HEADER, ("합계", "990,000", "700,000"))
    blocks = (statement(facts), paragraph("1. 기타유동자산"), unit(), grid)
    findings = verify_note_amounts(
        report, rule, load_notes(build_notes(tmp_path / "b.zip", *blocks))
    )
    assert {finding.total_concept for finding in findings} == {OTHER_ASSETS}
    assert (CURRENT, Verdict.POSSIBLE) in _verdicts(findings)


def test_reconciliation_to_the_old_standard_is_not_a_breakdown(tmp_path: Path) -> None:
    # 종전 금액과 새 금액이 한 표에 있어, 본문 금액의 내역으로 읽으면 종전 금액과 비교하게 된다.
    grid = table(
        [("구분", "당기말", "전기말")],
        ("재고자산", "900,000", "700,000"),
        ("영업이익", "1,000", "1,000"),
        ("종전 기준에 따른 영업이익", "1,000", "1,000"),
    )
    found = {
        rule.id: [f.verdict for f in _verify(tmp_path, rule, INVENTORY_FACTS, unit("원"), grid)]
        for rule in load_rules(ROOT)
        if rule.check is Check.NOTE_AMOUNT
    }
    assert found["note-amount"] == [Verdict.CONSISTENT] * 2
    assert set(found["note-amount-1118"]) == {Verdict.NOT_VERIFIABLE}
