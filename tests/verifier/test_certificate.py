import json
from decimal import Decimal

import pytest

from tests.xbrl_builder import ROOT
from worker.parsing.kisa import CERTIFICATES, SecurityDisclosure
from worker.parsing.model import SourceLocation
from worker.verifier.certificate import verify_certificates
from worker.verifier.finding import Cause, Finding, Group, Verdict
from worker.verifier.rule import Check, Rule, load_rules

RULES = {
    rule.check: rule
    for rule in load_rules(ROOT)
    if rule.check in (Check.KISA_CERTIFICATE_LENGTH, Check.KISA_CERTIFICATE_YEAR)
}
LENGTH = RULES[Check.KISA_CERTIFICATE_LENGTH]
YEAR = RULES[Check.KISA_CERTIFICATE_YEAR]


def _verify(rule: Rule, text: str | None, year: int = 2026) -> tuple[Finding, ...]:
    location = SourceLocation("k.xlsx", 7, "2016_2026")
    return verify_certificates([SecurityDisclosure(year, {}, location, text)], rule)


@pytest.mark.parametrize("rule", RULES.values(), ids=lambda rule: rule.id)
@pytest.mark.parametrize("case", ["valid", "violation"])
def test_rule_cases(rule: Rule, case: str) -> None:
    data = json.loads((ROOT / getattr(rule.tests, case)).read_text(encoding="utf-8"))
    (finding,) = _verify(rule, data["certificates"], data["year"])
    assert finding.verdict.value == data["expected"]


@pytest.mark.parametrize(
    ("period", "verdict"),
    [
        ("2023.1.5 ~ 2026.1.4", Verdict.CONSISTENT),
        ("2023.1.5 ~ 2026.1.5", Verdict.CONSISTENT),
        ("2020.2.29 ~ 2023.2.28", Verdict.CONSISTENT),
        ("2023.1.5 ~ 2026.1.2", Verdict.CONSISTENT),
        ("2023.1.5 ~ 2026.1.8", Verdict.CONSISTENT),
        ("2023.1.5 ~ 2026.1.1", Verdict.POSSIBLE),
        ("2023.1.5 ~ 2026.1.9", Verdict.POSSIBLE),
        ("2023.1.5 ~ 2025.1.4", Verdict.POSSIBLE),
        ("2026.1.4 ~ 2023.1.5", Verdict.POSSIBLE),
    ],
)
def test_isms_lasts_three_years_within_three_days(period: str, verdict: Verdict) -> None:
    (finding,) = _verify(LENGTH, f"ISMS({period})")
    assert finding.verdict is verdict


def test_length_finding_carries_everything_needed_to_recheck() -> None:
    (finding,) = _verify(LENGTH, "- ISMS (2023.1.5 ~ 2026.1.14)")
    assert (finding.rule_id, finding.rule_version) == (LENGTH.id, LENGTH.version)
    assert finding.statement == "2026년 정보보호 공시 인증"
    assert (finding.total_concept, finding.total_label) == (CERTIFICATES, "ISMS")
    assert (finding.cause, finding.group) == (Cause.PERIOD, Group.CHECK)
    result = finding.recalculation
    assert result is not None
    assert result.expression == "2023-01-05 + 3년 = 2026-01-05, 적힌 만료일 2026-01-14, 차이 9일"
    assert (result.difference, result.tolerance) == (Decimal(9), Decimal(3))
    (evidence,) = finding.evidence
    assert (evidence.label, evidence.location.line) == ("ISMS 2023.1.5 ~ 2026.1.14", 7)


@pytest.mark.parametrize(
    ("text", "label"),
    [
        (
            "정보보호 관리체계(ISMS) 인증\n(유효기간 : 2023.1.5~2026.1.4)",
            "정보보호 관리체계(ISMS) 인증",
        ),
        ("1. ISMS 인증 (유효기한: 2023.1.5~2026.1.4)", "ISMS 인증"),
        ("o ISMS(2023.1.5~2026.1.4)", "ISMS"),
        ("ISMS(정보보호 관리체계) 2023.1.5~2026.1.4", "ISMS(정보보호 관리체계)"),
    ],
)
def test_label_is_the_name_without_bullets(text: str, label: str) -> None:
    (finding,) = _verify(LENGTH, text)
    assert finding.total_label == label


def test_only_isms_has_a_known_length() -> None:
    assert _verify(LENGTH, "ISO 27001(2023.1.5 ~ 2024.1.4)") == ()


@pytest.mark.parametrize(
    ("period", "verdict"),
    [
        # 2026년 공시의 대상연도는 2025년이다.
        ("2025.12.31 ~ 2028.12.30", Verdict.CONSISTENT),
        ("2022.1.2 ~ 2025.1.1", Verdict.CONSISTENT),
        ("2024.1.1 ~ 2027.1.1", Verdict.CONSISTENT),
        ("2026.1.1 ~ 2028.12.31", Verdict.POSSIBLE),
        ("2022.1.1 ~ 2024.12.31", Verdict.POSSIBLE),
    ],
)
def test_certificate_overlaps_the_disclosed_year(period: str, verdict: Verdict) -> None:
    (finding,) = _verify(YEAR, f"ISO 27001({period})")
    assert finding.verdict is verdict


def test_year_finding_says_on_which_side_the_period_falls() -> None:
    after, before = _verify(YEAR, "ISMS(2026.1.5 ~ 2029.1.4)\nISO 27001(2021.1.1 ~ 2023.12.31)")
    assert after.reason == "공시대상연도가 끝난 뒤에 시작된 인증임"
    assert before.reason == "공시대상연도가 되기 전에 만료된 인증임"
    assert after.cause is Cause.PERIOD
    result = after.recalculation
    assert result is not None
    assert result.expression == (
        "공시대상연도 2025-01-01~2025-12-31과 유효기간 2026-01-05~2029-01-04이 겹치는 날 0일"
    )


def test_entries_without_a_readable_period_are_reported_once() -> None:
    text = "ISMS(2023.1.5 ~ 2026.1.4)\nISMS-P\nISO 27001\nISMS(2023.2.30 ~ 2026.2.1)"
    checked, unread = _verify(LENGTH, text)
    assert checked.verdict is Verdict.CONSISTENT
    assert unread.verdict is Verdict.NOT_VERIFIABLE
    assert unread.missing == ("ISMS-P 유효기간", "ISMS 유효기간")
    checked, unread = _verify(YEAR, text)
    assert unread.missing == ("ISMS-P 유효기간", "ISO 27001 유효기간", "ISMS 유효기간")


def test_a_period_written_by_month_is_too_coarse_for_its_length() -> None:
    (length,) = _verify(LENGTH, "ISMS(2023.1 ~ 2026.1)")
    assert length.verdict is Verdict.NOT_VERIFIABLE
    (year,) = _verify(YEAR, "ISMS(2023.1 ~ 2026.1)")
    assert year.verdict is Verdict.CONSISTENT


def test_a_reversed_period_cannot_be_placed_in_a_year() -> None:
    (finding,) = _verify(YEAR, "ISMS(2026.1.4 ~ 2023.1.5)")
    assert finding.verdict is Verdict.NOT_VERIFIABLE


@pytest.mark.parametrize("rule", RULES.values(), ids=lambda rule: rule.id)
def test_blank_is_reported_and_no_certificate_is_not(rule: Rule) -> None:
    (finding,) = _verify(rule, None)
    assert finding.verdict is Verdict.NOT_VERIFIABLE
    assert finding.missing == (CERTIFICATES,)
    assert _verify(rule, "해당사항 없음") == ()


def test_rules_start_with_their_first_covered_year() -> None:
    assert _verify(LENGTH, "ISMS(2017.1.1 ~ 2018.1.1)", 2018) == ()
    assert len(_verify(LENGTH, "ISMS(2017.1.1 ~ 2018.1.1)", 2019)) == 1
    assert _verify(YEAR, "ISMS(2023.1.1 ~ 2025.12.31)", 2021) == ()
    assert len(_verify(YEAR, "ISMS(2023.1.1 ~ 2025.12.31)", 2022)) == 1
