import json
from collections.abc import Sequence
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from tests.statements_builder import DURATION, Tagged, audited, build_filing, tagged
from tests.xbrl_builder import (
    ROLE,
    ROOT,
    SEPARATE,
    FactSpec,
    ReportSpec,
    build,
    load_case,
    members,
    write_zip,
)
from worker.parsing.audited import load_audited
from worker.parsing.statements import load_statements
from worker.parsing.xbrl import load_report
from worker.verifier.finding import Cause, Finding, Verdict
from worker.verifier.rule import Rule, load_rules
from worker.verifier.source_amount import verify_source_amounts

REVENUE, ASSETS, EQUITY = "ifrs-full_Revenue", "ifrs-full_Assets", "ifrs-full_Equity"
YEAR = "2025-01-01~2025-12-31"


@pytest.fixture
def rule() -> Rule:
    (found,) = [r for r in load_rules(ROOT) if r.id == "xbrl-source-amount"]
    return found


def _fact(concept: str, value: str, period: str = "2025-12-31", component: str = "") -> FactSpec:
    return FactSpec(concept, value, "0", SEPARATE, period, component)


def _verify(
    tmp_path: Path,
    rule: Rule,
    facts: Sequence[FactSpec],
    *groups: str,
    audit: Sequence[str] = (),
) -> tuple[Finding, ...]:
    report = load_report(build(tmp_path / "r.zip", ReportSpec(facts, [])))
    path = build_filing(tmp_path / "b.zip", *groups, separate=audit)
    return verify_source_amounts(report, rule, load_statements(path), load_audited(path))


def _balance(*amounts: str, contexts: Sequence[str] = ()) -> str:
    return tagged("BS_S", Tagged("자산총계", ASSETS, amounts, contexts))


@pytest.mark.parametrize("case", ["valid", "violation"])
def test_rule_cases(tmp_path: Path, rule: Rule, case: str) -> None:
    path = getattr(rule.tests, case)
    spec, expected = load_case(path)
    printed = json.loads((ROOT / path).read_text(encoding="utf-8"))["printed"]
    facts = [_fact(f.concept, f.value, f.period) for f in spec.facts]
    found = _verify(tmp_path, rule, facts, _balance(*printed))
    assert {str(f.period): f.verdict.value for f in found} == expected


def test_mismatch_carries_everything_needed_to_recheck(tmp_path: Path, rule: Rule) -> None:
    found = _verify(tmp_path, rule, [_fact(ASSETS, "900")], _balance("1,000", ""))
    (finding,) = found
    assert finding.verdict is Verdict.POSSIBLE
    assert finding.reason == "XBRL 금액이 같은 보고서의 재무제표에 적힌 금액과 다름"
    assert finding.total_label == "자산총계"
    assert finding.recalculation is not None
    assert finding.recalculation.expression == "재무제표에 적힌 금액 1,000 = 1,000"
    assert finding.recalculation.difference == Decimal(-100)
    assert [e.location.file for e in finding.evidence] == [
        "entity00000001_2025-12-31.xbrl",
        "20260318000001.xml",
    ]


def test_cell_is_matched_by_its_context_name(tmp_path: Path, rule: Rule) -> None:
    """같은 항목이 여러 자본 구성요소로 있어도 칸에 적힌 컨텍스트로 하나를 고른다."""
    facts = [
        _fact(EQUITY, "100", component="ifrs-full_IssuedCapitalMember"),
        _fact(EQUITY, "700", component="ifrs-full_RetainedEarningsMember"),
    ]
    row = Tagged("2025.12.31 (기말자본)", EQUITY, ("100", "790"), ("c0", "c1"))
    group = tagged("EF_S", row, terms=DURATION, columns=("자본금", "이익잉여금"))
    found = _verify(tmp_path, rule, facts, group)
    assert [(f.total_label, f.verdict) for f in found] == [
        ("2025.12.31 (기말자본) / 자본금", Verdict.CONSISTENT),
        ("2025.12.31 (기말자본) / 이익잉여금", Verdict.POSSIBLE),
    ]
    assert str(found[1].period) == "2025-12-31"


@pytest.mark.parametrize(
    ("printed", "negated", "cause", "reason"),
    [
        ("(500)", True, None, "같음"),
        ("500", True, Cause.SIGN, "부호만 반대"),
        ("(500)", False, Cause.SIGN, "부호만 반대"),
        ("500,000", False, Cause.XBRL_VALUE, "1,000배"),
        ("501", False, None, "같음"),
        ("502", False, Cause.XBRL_VALUE, "다름"),
    ],
)
def test_sign_and_scale(
    tmp_path: Path, rule: Rule, printed: str, negated: bool, cause: Cause | None, reason: str
) -> None:
    row = Tagged("유형자산의 취득", REVENUE, (printed, ""), negated=negated)
    group = tagged("CF_S", row, terms=DURATION)
    (finding,) = _verify(tmp_path, rule, [_fact(REVENUE, "500", YEAR)], group)
    assert finding.verdict is (Verdict.POSSIBLE if cause else Verdict.CONSISTENT)
    assert finding.cause is cause
    assert reason in finding.reason


def test_cash_balance_in_the_cash_flow_statement(tmp_path: Path, rule: Rule) -> None:
    """현금흐름표의 기말현금은 열이 기간이지만 XBRL에는 시점 값으로 있다."""
    group = tagged("CF_S", Tagged("기말현금", ASSETS, ("900", "")), terms=DURATION)
    (finding,) = _verify(tmp_path, rule, [_fact(ASSETS, "900")], group)
    assert finding.verdict is Verdict.CONSISTENT


@pytest.mark.parametrize(
    ("audit_amount", "cause", "reason"),
    [
        (
            "10,000",
            Cause.XBRL_VALUE,
            "감사보고서의 금액은 보고서 본문과 같아 XBRL 값이 잘못된 것일 수 있음",
        ),
        (
            "9,000",
            Cause.AMOUNT,
            "감사보고서의 금액은 XBRL과 같아 보고서 본문이 잘못된 것일 수 있음",
        ),
        ("7,000", Cause.XBRL_VALUE, "감사보고서의 금액은 둘 다와 다름(7,000)"),
    ],
)
def test_audit_report_tells_which_side_is_wrong(
    tmp_path: Path, rule: Rule, audit_amount: str, cause: Cause, reason: str
) -> None:
    facts = [_fact(ASSETS, "9000"), _fact(ASSETS, "8000", "2024-12-31")]
    audit = audited("재무상태표", ("자산총계", "", audit_amount, "8,000"))
    found = _verify(tmp_path, rule, facts, _balance("10,000", "8,000"), audit=[audit])
    assert found[0].reason.endswith(reason)
    assert found[0].cause is cause
    assert found[0].evidence[-1].location.file == "20260318000001_00760.xml"
    assert found[1].verdict is Verdict.CONSISTENT


@pytest.mark.parametrize(
    ("facts", "amounts", "reason"),
    [
        ([_fact(REVENUE, "1")], ("1,000", ""), "XBRL에서 같은 항목과 기간의 값을 찾지 못함"),
        ([_fact(ASSETS, "1")], ("1,0,0", ""), "재무제표에 적힌 금액을 읽을 수 없음: 1,0,0"),
        (
            [_fact(ASSETS, "1"), _fact(ASSETS, "5")],
            ("1", ""),
            "ifrs-full_Assets: 같은 항목이 서로 다른 값으로 보고됨",
        ),
    ],
)
def test_not_verifiable(
    tmp_path: Path, rule: Rule, facts: Sequence[FactSpec], amounts: Sequence[str], reason: str
) -> None:
    (finding,) = _verify(tmp_path, rule, facts, _balance(*amounts))
    assert (finding.verdict, finding.reason) == (Verdict.NOT_VERIFIABLE, reason)


def test_equity_column_missing_from_xbrl(tmp_path: Path, rule: Rule) -> None:
    """자본변동표의 열은 기간이 아니라서 컨텍스트로 찾지 못하면 비교하지 않는다."""
    row = Tagged("기말자본", EQUITY, ("1,000", ""), ("c9", ""))
    group = tagged("EF_S", row, terms=DURATION, columns=("자본금", "이익잉여금"))
    (finding,) = _verify(tmp_path, rule, [_fact(EQUITY, "1000")], group)
    assert finding.reason == "XBRL에서 같은 항목과 기간의 값을 찾지 못함"


def test_audit_report_without_a_readable_amount(tmp_path: Path, rule: Rule) -> None:
    facts = [_fact(ASSETS, "9000"), _fact(ASSETS, "8000", "2024-12-31")]
    audit = audited("재무상태표", ("자산총계", "", "1,0,0", "8,000"))
    found = _verify(tmp_path, rule, facts, _balance("10,000", "8,000"), audit=[audit])
    assert "감사보고서" not in found[0].reason


def test_blank_cell_where_xbrl_has_an_amount(tmp_path: Path, rule: Rule) -> None:
    facts = [_fact(ASSETS, "900"), _fact(ASSETS, "0", "2024-12-31")]
    (finding,) = _verify(tmp_path, rule, facts, _balance("", ""))
    assert finding.verdict is Verdict.POSSIBLE
    assert "재무제표에는 비어 있음" in finding.reason


def test_amount_shown_in_thousands_in_one_cell(tmp_path: Path, rule: Rule) -> None:
    """원 단위 표의 한 칸만 천원 단위로 나눠 소수점까지 보여 주는 공시가 있다."""
    fact = FactSpec(ASSETS, "1000007000", "-3", SEPARATE)
    (finding,) = _verify(tmp_path, rule, [fact], _balance("1,000,007", ""))
    assert (finding.verdict, finding.cause) == (Verdict.REVIEW, Cause.COVERAGE)
    assert "1,000으로 나눠" in finding.reason


def test_normalized_name_is_matched_by_the_name_in_the_filing(tmp_path: Path, rule: Rule) -> None:
    report = load_report(build(tmp_path / "r.zip", ReportSpec([_fact(ASSETS, "900")], [])))
    renamed = replace(report, facts=tuple(replace(f, concept="std_A") for f in report.facts))
    path = build_filing(tmp_path / "b.zip", _balance("1,000", ""))
    (finding,) = verify_source_amounts(renamed, rule, load_statements(path), None)
    assert finding.verdict is Verdict.POSSIBLE


def test_zero_without_a_fact_is_not_reported(tmp_path: Path, rule: Rule) -> None:
    assert _verify(tmp_path, rule, [_fact(REVENUE, "1")], _balance("-", "0")) == ()


def test_row_without_an_item_name_among_named_rows(tmp_path: Path, rule: Rule) -> None:
    group = _balance("900", "").replace(
        "<TBODY>\n<TR>", "<TBODY>\n<TR><TE>기타자산</TE><TE>5</TE><TE>-</TE></TR><TR>", 1
    )
    found = _verify(tmp_path, rule, [_fact(ASSETS, "900")], group)
    assert [(f.total_label, f.verdict) for f in found] == [
        ("기타자산", Verdict.NOT_VERIFIABLE),
        ("자산총계", Verdict.CONSISTENT),
    ]
    assert found[0].reason == "본문의 이 줄에 XBRL 항목 이름이 없음"


def test_unreadable_and_missing_documents(tmp_path: Path, rule: Rule) -> None:
    facts = [_fact(ASSETS, "900")]
    (finding,) = _verify(tmp_path, rule, facts, _balance("1", "2").replace("원)", "USD)"))
    assert finding.reason == "재무상태표를 읽지 못함: 금액 단위를 알 수 없음: USD"
    unnamed = _balance("1", "2").replace(f'ACODE="{ASSETS}" ', "")
    (finding,) = _verify(tmp_path, rule, facts, unnamed)
    assert finding.reason == "본문의 표에 XBRL 항목 이름이 붙은 금액이 없음"
    (finding,) = _verify(tmp_path, rule, facts)
    assert finding.reason == "XBRL 항목 이름이 붙은 재무제표를 찾지 못함"
    report = load_report(build(tmp_path / "r.zip", ReportSpec(facts, [])))
    (finding,) = verify_source_amounts(report, rule, None, None)
    assert finding.reason == "공시 원본이 없어 비교하지 않음"


def test_outside_the_rule_period(tmp_path: Path, rule: Rule) -> None:
    late = rule.model_copy(update={"valid_to": rule.valid_from})
    (finding,) = _verify(tmp_path, late, [_fact(ASSETS, "900")], _balance("1", "2"))
    assert finding.reason == "규칙의 유효기간 밖"


def test_scope_outside_the_rule(tmp_path: Path, rule: Rule) -> None:
    narrow = rule.model_copy(
        update={"applies_to": rule.applies_to.model_copy(update={"scopes": ()})}
    )
    assert _verify(tmp_path, narrow, [_fact(ASSETS, "900")], _balance("1", "2")) == ()


CASH_ROLE, PAID = "http://example.com/role/D520005", "ifrs-full_Purchase"


@pytest.mark.parametrize(
    ("presented", "printed", "verdict"),
    [
        ([(CASH_ROLE, PAID, "negatedLabel")], None, Verdict.CONSISTENT),
        ([(CASH_ROLE, PAID, "negatedTerseLabel")], None, Verdict.CONSISTENT),
        # 본문에 적힌 표시가 먼저다.
        ([(CASH_ROLE, PAID, "negatedLabel")], False, Verdict.POSSIBLE),
        ([(CASH_ROLE, PAID, "label")], None, Verdict.POSSIBLE),
        # 다른 재무제표의 지정이나, 한 재무제표에서 엇갈린 지정은 쓰지 않는다.
        ([("http://example.com/role/D210005", PAID, "negatedLabel")], None, Verdict.NOT_VERIFIABLE),
        (
            [(CASH_ROLE, PAID, "negatedLabel"), (CASH_ROLE, PAID, "label")],
            None,
            Verdict.NOT_VERIFIABLE,
        ),
        ([], None, Verdict.NOT_VERIFIABLE),
    ],
)
def test_sign_follows_the_presentation_when_the_body_does_not_say(
    tmp_path: Path,
    rule: Rule,
    presented: list[tuple[str, str, str]],
    printed: bool | None,
    verdict: Verdict,
) -> None:
    roles = {
        CASH_ROLE: "[D520005] 현금흐름표, 간접법 - 별도 | Statement",
        "http://example.com/role/D210005": "[D210005] 재무상태표 - 별도 | Statement",
        "http://example.com/role/D822105": "[D822105] 유형자산의 공시 - 별도 | Disclosure",
    }
    notes = [("http://example.com/role/D822105", PAID, "label")]
    facts = [_fact(PAID, "500", YEAR)]
    spec = ReportSpec(facts, [], roles, presented=[*presented, *notes] if presented else ())
    body = tagged(
        "CF_S", Tagged("유형자산의 취득", PAID, ("(500)", ""), negated=printed), terms=DURATION
    )
    report = load_report(build(tmp_path / "r.zip", spec))
    path = build_filing(tmp_path / "b.zip", body)
    (finding,) = verify_source_amounts(report, rule, load_statements(path), None)
    assert finding.verdict is verdict


@pytest.mark.parametrize("presentation", ["<broken", None])
def test_unreadable_presentation_does_not_stop_the_other_checks(
    tmp_path: Path, rule: Rule, presentation: str | None
) -> None:
    spec = ReportSpec([_fact(ASSETS, "900")], [], presented=[(ROLE, ASSETS, "label")])
    files = members(spec)
    (name,) = [name for name in files if name.endswith("_pre.xml")]
    if presentation is None:
        presentation = files[name].replace(f'xlink:to="{ASSETS}"', 'xlink:to="없는 항목"')
    report = load_report(write_zip(tmp_path / "r.zip", files | {name: presentation}))
    path = build_filing(tmp_path / "b.zip", _balance("900", ""))
    (finding,) = verify_source_amounts(report, rule, load_statements(path), None)
    assert finding.verdict is Verdict.CONSISTENT
