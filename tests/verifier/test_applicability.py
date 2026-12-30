from dataclasses import replace
from pathlib import Path

import pytest

from tests.xbrl_builder import ROOT, FactSpec, ReportSpec, build
from worker.parsing.model import XbrlReport
from worker.parsing.xbrl import load_report
from worker.verifier.applicability import not_applicable
from worker.verifier.finding import Finding, Verdict
from worker.verifier.rule import Report, Rule, load_rules


def _rule(*reports: Report) -> Rule:
    rule = next(r for r in load_rules(ROOT) if r.id == "note-amount")
    return rule.model_copy(
        update={"applies_to": rule.applies_to.model_copy(update={"reports": reports})}
    )


def _report(tmp_path: Path, title: str) -> XbrlReport:
    document = {"DocumentTitle": [("ko", title)]} if title else {}
    return load_report(
        build(
            tmp_path / "r.zip",
            ReportSpec([FactSpec("ifrs-full_Assets", "1")], [], document=document),
        )
    )


@pytest.mark.parametrize(
    ("title", "kind"),
    [
        ("사업보고서", Report.ANNUAL),
        ("반기보고서", Report.HALF),
        ("분기보고서", Report.QUARTER),
        ("1분기보고서", Report.QUARTER),
        ("3분기 보고서", Report.QUARTER),
    ],
)
def test_rule_runs_only_on_its_reports(tmp_path: Path, title: str, kind: Report) -> None:
    report = _report(tmp_path, title)
    assert not_applicable(report, _rule(kind)) is None
    others = [other for other in Report if other is not kind]
    finding = not_applicable(report, _rule(*others))
    assert finding is not None
    assert finding.verdict is Verdict.NOT_VERIFIABLE
    assert finding.reason == f"{kind}에는 적용하지 않는 규칙"


def test_rules_that_need_xbrl_do_not_run_on_a_body_alone(tmp_path: Path) -> None:
    report = replace(_report(tmp_path, "사업보고서"), instance_file="")
    refused = {rule.id for rule in load_rules(ROOT) if not_applicable(report, rule)}
    annual = {rule.id for rule in load_rules(ROOT) if Report.ANNUAL in rule.applies_to.reports}
    body = {"audited-statement-amount", "statement-unit", "statement-scope"}
    body |= {"note-unit", "summary-unit", "statement-scope-1118", "note-unit-1118"}
    body |= {"operating-profit-reconciliation", "line-item-reconciliation"}
    assert annual - refused == body
    finding = not_applicable(report, _rule(Report.ANNUAL))
    assert finding is not None
    assert finding.reason == "XBRL 파일이 없어 비교하지 않음"


@pytest.mark.parametrize(
    ("title", "shown"), [("", "표시 없음"), ("감사보고서", "감사보고서"), ("반기", "반기")]
)
def test_unknown_report_is_not_guessed(tmp_path: Path, title: str, shown: str) -> None:
    finding: Finding | None = not_applicable(_report(tmp_path, title), _rule(*Report))
    assert finding is not None
    assert finding.verdict is Verdict.NOT_VERIFIABLE
    assert finding.reason == f"보고서 종류를 알 수 없음: {shown}"
