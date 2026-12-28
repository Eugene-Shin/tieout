import json
from decimal import Decimal

import pytest

from tests.xbrl_builder import ROOT
from worker.parsing.kisa import (
    INVESTMENT_RATIO,
    IT_INVESTMENT,
    IT_STAFF,
    SECURITY_INVESTMENT,
    SECURITY_STAFF,
    STAFF_RATIO,
    SecurityDisclosure,
)
from worker.parsing.model import SourceLocation
from worker.verifier.finding import Cause, Finding, Verdict
from worker.verifier.ratio import verify_ratios
from worker.verifier.rule import Check, Rule, load_rules

COLUMNS = {
    Check.KISA_INVESTMENT_RATIO: (IT_INVESTMENT, SECURITY_INVESTMENT, INVESTMENT_RATIO),
    Check.KISA_STAFF_RATIO: (IT_STAFF, SECURITY_STAFF, STAFF_RATIO),
}
RULES = {rule.id: rule for rule in load_rules(ROOT) if rule.check in COLUMNS}
INVESTMENT = RULES["kisa-investment-ratio"]
OLD_INVESTMENT = RULES["kisa-investment-ratio-2022"]
UNSOURCED_INVESTMENT = RULES["kisa-investment-ratio-before-2019"]
STAFF = RULES["kisa-staff-ratio"]


def _verify(
    rule: Rule, whole: str | None, part: str | None, ratio: str | None, year: int | None = None
) -> Finding:
    if year is None:
        year = rule.valid_from.year
    (finding,) = verify_ratios([_disclosure(rule, whole, part, ratio, year)], rule)
    return finding


def _disclosure(
    rule: Rule, whole: str | None, part: str | None, ratio: str | None, year: int
) -> SecurityDisclosure:
    values = dict.fromkeys((name for names in COLUMNS.values() for name in names), Decimal(0))
    given = [None if text is None else Decimal(text) for text in (whole, part, ratio)]
    return SecurityDisclosure(
        year=year,
        values={**values, **dict(zip(COLUMNS[rule.check], given, strict=True))},
        location=SourceLocation("k.xlsx", 7, "2016_2026"),
    )


@pytest.mark.parametrize("rule", RULES.values(), ids=RULES.keys())
@pytest.mark.parametrize("case", ["valid", "violation"])
def test_rule_cases(rule: Rule, case: str) -> None:
    data = json.loads((ROOT / getattr(rule.tests, case)).read_text(encoding="utf-8"))
    whole, part, ratio = (str(data[key]) for key in ("whole", "part", "ratio"))
    finding = _verify(rule, whole, part, ratio, data["year"])
    assert finding.verdict.value == data["expected"]


def test_finding_carries_everything_needed_to_recheck() -> None:
    finding = _verify(INVESTMENT, "3000000000", "200000000", "9.9", 2026)
    assert (finding.rule_id, finding.rule_version) == (INVESTMENT.id, INVESTMENT.version)
    assert finding.statement == "2026년 정보보호 공시 투자현황"
    result = finding.recalculation
    assert result is not None
    assert result.expression == "200,000,000 ÷ 3,000,000,000 × 100 = 6.6667"
    assert (result.difference, result.tolerance) == (Decimal("3.2333"), Decimal("0.1"))
    assert [e.concept for e in finding.evidence] == [
        INVESTMENT_RATIO,
        SECURITY_INVESTMENT,
        IT_INVESTMENT,
    ]
    assert {e.location.line for e in finding.evidence} == {7}


@pytest.mark.parametrize(
    ("part", "ratio", "consistent"),
    [
        ("5460", "5.5", True),  # 반올림
        ("5460", "5.4", True),  # 절사
        ("5446", "5.5", True),  # 5.446 → 5.45 → 5.5, 두 번 반올림
        ("5460", "5.3", False),
        ("5390", "5.5", False),
        ("5460", "7", False),
        ("9748", "0", False),
    ],
)
def test_tolerance_is_one_unit_of_the_last_reported_digit(
    part: str, ratio: str, consistent: bool
) -> None:
    finding = _verify(INVESTMENT, "100000", part, ratio)
    assert (finding.verdict is Verdict.CONSISTENT) is consistent


def test_whole_numbers_are_read_loosely_only_before_the_one_decimal_guideline() -> None:
    # 10.758%를 10이나 11로 적은 공시. 2023년부터는 소수점 첫째 자리까지 적어야 한다.
    assert _verify(OLD_INVESTMENT, "100000", "10758", "10").verdict is Verdict.CONSISTENT
    finding = _verify(INVESTMENT, "100000", "10758", "11")
    assert finding.verdict is Verdict.POSSIBLE
    assert "정수로" in finding.reason
    assert finding.cause is Cause.COVERAGE
    assert "정수로" not in _verify(INVESTMENT, "100000", "10758", "20").reason
    assert _verify(OLD_INVESTMENT, "100000", "10758", "10.5").verdict is Verdict.POSSIBLE


@pytest.mark.parametrize("year", range(2016, 2028))
@pytest.mark.parametrize("check", COLUMNS)
def test_every_year_is_covered_by_exactly_one_rule(check: Check, year: int) -> None:
    findings = [
        finding
        for rule in RULES.values()
        if rule.check is check
        for finding in verify_ratios([_disclosure(rule, "100", "10", "10", year)], rule)
    ]
    assert len(findings) == 1


def test_years_without_a_confirmed_guideline_need_review() -> None:
    assert _verify(UNSOURCED_INVESTMENT, "100", "10", "20").verdict is Verdict.REVIEW


def test_small_headcounts_have_a_wider_range() -> None:
    # 0.6명과 6.1명은 각각 ±0.05명이라 비율이 8.9~10.7% 사이일 수 있다.
    assert _verify(STAFF, "6.1", "0.6", "10.7").verdict is Verdict.CONSISTENT
    assert _verify(STAFF, "6.1", "0.6", "11.5").verdict is Verdict.POSSIBLE
    # 금액은 원 단위 그대로라 같은 숫자라도 넓히지 않는다.
    assert _verify(INVESTMENT, "61", "6", "10.7").verdict is Verdict.POSSIBLE


def test_blank_and_zero_denominator_are_reported() -> None:
    blank = _verify(STAFF, "40", None, None)
    assert blank.verdict is Verdict.NOT_VERIFIABLE
    assert blank.missing == (SECURITY_STAFF, STAFF_RATIO)

    zero = _verify(INVESTMENT, "0", "0", "0")
    assert zero.verdict is Verdict.NOT_VERIFIABLE
    assert "분모" in zero.reason
