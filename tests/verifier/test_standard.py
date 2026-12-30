"""회계연도 시작일로 제1001호와 제1118호 가운데 어느 규칙을 쓸지 정하는지 본다."""

from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from tests.xbrl_builder import ROOT, SEPARATE, FactSpec, ReportSpec, build
from worker.parsing.model import Period, XbrlReport
from worker.parsing.xbrl import load_report
from worker.verifier.applicability import not_applicable
from worker.verifier.rule import Rule, Standard, Tier, load_rules
from worker.verifier.standard import OPERATING_PROFIT, in_force, standard_of

OLD, NEW = Standard.KIFRS_1001, Standard.KIFRS_1118
RULE = next(rule for rule in load_rules(ROOT) if rule.id == "opening-equity-balance")


def _report(
    tmp_path: Path, period: Period | None, fact: FactSpec | None = None, title: str = "사업보고서"
) -> XbrlReport:
    facts = [fact or FactSpec("ifrs-full_Assets", "1")]
    report = load_report(build(tmp_path / "r.zip", ReportSpec(facts, [])))
    return replace(report, metadata=replace(report.metadata, period=period, report_type=title))


def _rule(standard: Standard | None, last_start: date | None = None) -> Rule:
    return RULE.model_copy(update={"standard": standard, "last_start": last_start})


@pytest.mark.parametrize(
    ("start", "end", "standard"),
    [
        (date(2025, 1, 1), date(2025, 12, 31), OLD),
        # 3월 결산 회사의 2027년 3월 사업보고서는 아직 옛 기준이다.
        (date(2026, 4, 1), date(2027, 3, 31), OLD),
        (date(2026, 12, 31), date(2027, 12, 30), OLD),
        (date(2027, 1, 1), date(2027, 3, 31), NEW),
        (date(2027, 1, 1), date(2027, 12, 31), NEW),
        # 시작일이 없어도 2026년에 끝났으면 그 전에 시작했다.
        (None, date(2026, 12, 31), OLD),
        (None, date(2027, 3, 31), None),
    ],
)
def test_the_fiscal_year_start_decides_the_standard(
    tmp_path: Path, start: date | None, end: date, standard: Standard | None
) -> None:
    assert standard_of(_report(tmp_path, Period(end, start))) is standard


@pytest.mark.parametrize(("end", "standard"), [("2026-12-31", OLD), ("2027-03-31", None)])
def test_amount_dates_are_used_when_the_filing_has_no_period(
    tmp_path: Path, end: str, standard: Standard | None
) -> None:
    fact = FactSpec("ifrs-full_Assets", "1", period=end)
    assert standard_of(_report(tmp_path, None, fact)) is standard


def test_an_empty_filing_has_no_standard(tmp_path: Path) -> None:
    assert standard_of(replace(_report(tmp_path, None), facts=())) is None


@pytest.mark.parametrize("member", [FactSpec("a", "1").member, SEPARATE])
def test_early_adopters_are_found_by_the_new_operating_profit(tmp_path: Path, member: str) -> None:
    period = Period(date(2026, 12, 31), date(2026, 1, 1))
    fact = FactSpec(OPERATING_PROFIT, "1", member=member, period="2026-01-01~2026-12-31")
    assert standard_of(_report(tmp_path, period, fact)) is NEW


@pytest.mark.parametrize(
    "fact",
    [
        # 주석에서 적용 예정인 기준의 영향을 미리 적은 금액.
        FactSpec(
            OPERATING_PROFIT, "1", period="2026-01-01~2026-12-31", component="ifrs-full_X_Member"
        ),
        FactSpec(OPERATING_PROFIT, "1", period="2025-01-01~2025-12-31"),
    ],
)
def test_other_uses_of_the_new_item_do_not_mean_early_adoption(
    tmp_path: Path, fact: FactSpec
) -> None:
    period = Period(date(2026, 12, 31), date(2026, 1, 1))
    assert standard_of(_report(tmp_path, period, fact)) is OLD


def test_only_the_rules_of_the_filings_standard_are_in_force(tmp_path: Path) -> None:
    old = _report(tmp_path, Period(date(2025, 12, 31), date(2025, 1, 1)))
    new = _report(tmp_path, Period(date(2027, 12, 31), date(2027, 1, 1)))
    assert [in_force(old, _rule(s)) for s in (None, OLD, NEW)] == [True, True, False]
    assert [in_force(new, _rule(s)) for s in (None, OLD, NEW)] == [True, False, True]


def test_a_rule_ends_with_its_last_fiscal_year(tmp_path: Path) -> None:
    rule = _rule(NEW, last_start=date(2029, 12, 31))
    last = _report(tmp_path, Period(date(2030, 12, 30), date(2029, 12, 31)))
    after = _report(tmp_path, Period(date(2030, 12, 31), date(2030, 1, 1)))
    assert (in_force(last, rule), in_force(after, rule)) == (True, False)


def test_an_unknown_start_is_reported_instead_of_guessed(tmp_path: Path) -> None:
    unknown = _report(tmp_path, Period(date(2027, 3, 31)))
    for standard in Standard:
        assert in_force(unknown, _rule(standard, last_start=date(2029, 12, 31)))
        finding = not_applicable(unknown, _rule(standard))
        assert finding is not None
        assert finding.reason == "회계연도 시작일을 알 수 없어 어느 기준서를 따르는지 정할 수 없음"
    assert not_applicable(unknown, _rule(None)) is None


def test_each_old_rule_has_a_new_one_that_compares_the_same_way() -> None:
    rules = {rule.id: rule for rule in load_rules(ROOT)}
    old = {id_ for id_, rule in rules.items() if rule.standard is OLD}
    assert old == {
        "equity-component-balance",
        "opening-equity-balance",
        "note-amount",
        "note-unit",
        "statement-scope",
    }
    for id_ in old:
        before, after = rules[id_], rules[f"{id_}-1118"]
        assert after.standard is NEW
        for name in ("check", "tolerance", "applies_to", "restated_by", "allowed_difference"):
            assert getattr(before, name) == getattr(after, name), name
        for link, other in zip(before.links, after.links, strict=True):
            kept = other.may_include[: len(link.may_include)]
            assert other.model_copy(update={"may_include": kept}) == link


def test_new_standard_rules_never_confirm_an_error() -> None:
    new = [rule for rule in load_rules(ROOT) if rule.standard is NEW]
    assert {rule.tier for rule in new} <= {Tier.C, Tier.D}
