"""오탐 검사를 통과한 사업연도와 보고서 종류에서만 "오류"로 확정한다.

처음 나온 사업연도는 양식이나 기준이 바뀌었을 수 있다. 새 공시로 확인하기 전에는 "불일치
가능성"까지만 말한다. 확인한 범위는 규칙 파일의 confirmed_through, unconfirmed_years,
confirmed_reports에 적는다.
"""

from collections.abc import Iterable
from dataclasses import replace

from worker.parsing.model import XbrlReport
from worker.verifier.applicability import report_kind
from worker.verifier.finding import Finding, Hold, Verdict
from worker.verifier.rule import Rule

_REASONS = {
    Hold.NEW_YEAR: "이 사업연도는 아직 분석 및 반영 중이라 확정하지 않음",
    Hold.FAILED_YEAR: "이 규칙이 오탐 검사를 통과하지 못한 사업연도라 확정하지 않음",
    Hold.UNKNOWN_YEAR: "공시의 사업연도를 알 수 없어 확정하지 않음",
    Hold.UNCHECKED_REPORT: "이 규칙의 오탐 검사를 아직 하지 않은 보고서 종류라 확정하지 않음",
}


def is_new_year(report: XbrlReport, rules: Iterable[Rule]) -> bool:
    """이 공시의 사업연도를 아직 확인하지 않은 규칙이 있는지. 낮춘 지적이 없어도 참일 수 있다."""
    return any(_hold(report, rule) is Hold.NEW_YEAR for rule in rules)


def hold_errors(
    report: XbrlReport, rule: Rule, findings: tuple[Finding, ...]
) -> tuple[Finding, ...]:
    """확인하지 않은 연도나 보고서 종류의 "오류"를 낮추고 까닭을 hold에 남긴다."""
    hold = _hold(report, rule)
    if hold is None:
        return findings
    return tuple(
        replace(f, verdict=Verdict.POSSIBLE, reason=f"{f.reason}. {_REASONS[hold]}", hold=hold)
        if f.verdict is Verdict.ERROR
        else f
        for f in findings
    )


def _hold(report: XbrlReport, rule: Rule) -> Hold | None:
    """비교한 금액의 날짜가 아니라 공시의 사업연도로 가린다."""
    if rule.confirmed_through is None:
        return None  # "오류"를 내지 않는 C·D등급.
    period = report.metadata.period
    if period is None:
        return Hold.UNKNOWN_YEAR
    year = period.end.year
    if year > rule.confirmed_through:
        return Hold.NEW_YEAR
    if any(years.first <= year <= years.last for years in rule.unconfirmed_years):
        return Hold.FAILED_YEAR
    if report_kind(report) not in rule.confirmed_reports:
        return Hold.UNCHECKED_REPORT
    return None
