"""확인한 사업연도의 공시에서만 "오류"가 남는지 본다."""

from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from tests.xbrl_builder import ROOT, FactSpec, ReportSpec, build
from worker.parsing.model import Period, XbrlReport
from worker.parsing.xbrl import load_report
from worker.verifier.confirmed_year import hold_errors, is_new_year
from worker.verifier.finding import Cause, Finding, Hold, Verdict
from worker.verifier.rule import Rule, Tier, YearRange, load_rules

RULES = load_rules(ROOT)
RULE = next(rule for rule in RULES if rule.id == "equity-component-balance").model_copy(
    update={"unconfirmed_years": (YearRange(first=2011, last=2022),)}
)


def _report(tmp_path: Path, year: int | None) -> XbrlReport:
    report = load_report(build(tmp_path / "r.zip", ReportSpec([FactSpec("a", "1")], [])))
    period = Period(date(year, 12, 31), date(year, 1, 1)) if year else None
    return replace(report, metadata=replace(report.metadata, period=period))


def _finding(verdict: Verdict, cause: Cause | None = Cause.AMOUNT) -> Finding:
    return Finding(RULE.id, 1, verdict, "표", None, None, "a", "가", "다름", cause=cause)


@pytest.mark.parametrize(
    ("year", "hold"),
    [
        (2010, None),
        (2011, Hold.FAILED_YEAR),
        (2022, Hold.FAILED_YEAR),
        (2023, None),
        (2025, None),
        (2026, Hold.NEW_YEAR),
        (None, Hold.UNKNOWN_YEAR),
    ],
)
def test_errors_stay_only_in_confirmed_years(
    tmp_path: Path, year: int | None, hold: Hold | None
) -> None:
    (found,) = hold_errors(_report(tmp_path, year), RULE, (_finding(Verdict.ERROR),))
    assert found.hold is hold
    assert found.verdict is (Verdict.ERROR if hold is None else Verdict.POSSIBLE)
    assert found.cause is Cause.AMOUNT
    assert found.reason.startswith("다름")
    assert (found.reason == "다름") is (hold is None)


@pytest.mark.parametrize(
    ("title", "hold"),
    [
        ("사업보고서", None),
        ("반기보고서", Hold.UNCHECKED_REPORT),
        ("3분기보고서", Hold.UNCHECKED_REPORT),
        (None, Hold.UNCHECKED_REPORT),
    ],
)
def test_errors_stay_only_in_checked_reports(
    tmp_path: Path, title: str | None, hold: Hold | None
) -> None:
    report = _report(tmp_path, 2025)
    report = replace(report, metadata=replace(report.metadata, report_type=title))
    (found,) = hold_errors(report, RULE, (_finding(Verdict.ERROR),))
    assert found.hold is hold
    assert found.verdict is (Verdict.ERROR if hold is None else Verdict.POSSIBLE)
    assert not is_new_year(report, RULES)


def test_new_year_comes_before_the_unchecked_report(tmp_path: Path) -> None:
    report = _report(tmp_path, 2026)
    report = replace(report, metadata=replace(report.metadata, report_type="반기보고서"))
    (found,) = hold_errors(report, RULE, (_finding(Verdict.ERROR),))
    assert found.hold is Hold.NEW_YEAR


def test_new_year_is_described_as_in_progress(tmp_path: Path) -> None:
    (found,) = hold_errors(_report(tmp_path, 2026), RULE, (_finding(Verdict.ERROR),))
    assert "분석 및 반영 중" in found.reason


def test_other_verdicts_are_untouched(tmp_path: Path) -> None:
    findings = (
        _finding(Verdict.CONSISTENT, None),
        _finding(Verdict.POSSIBLE),
        _finding(Verdict.REVIEW),
        _finding(Verdict.NOT_VERIFIABLE, None),
    )
    assert hold_errors(_report(tmp_path, 2026), RULE, findings) == findings


def test_new_year_is_known_without_any_lowered_finding(tmp_path: Path) -> None:
    assert is_new_year(_report(tmp_path, 2026), RULES)
    assert not is_new_year(_report(tmp_path, 2025), RULES)
    assert not is_new_year(_report(tmp_path, None), RULES)
    unconfirming: list[Rule] = [r for r in RULES if r.tier not in (Tier.A, Tier.B)]
    assert not is_new_year(_report(tmp_path, 2026), unconfirming)


def test_repository_rules_keep_failed_years_unconfirmed() -> None:
    held = {rule.id: rule.unconfirmed_years for rule in RULES if rule.unconfirmed_years}
    assert held == {
        "audited-statement-amount": (YearRange(first=2023, last=2025),),
        "equity-component-balance": (
            YearRange(first=2011, last=2022),
            YearRange(first=2025, last=2025),
        ),
    }
