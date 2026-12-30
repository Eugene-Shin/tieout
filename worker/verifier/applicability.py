"""규칙을 돌리기 전에, 그 규칙을 쓸 수 있는 보고서인지 본다."""

import re

from worker.parsing.model import XbrlReport
from worker.verifier.finding import Finding, Verdict
from worker.verifier.rule import Check, Report, Rule
from worker.verifier.standard import standard_of

# 분기보고서는 문서 정보에 "1분기보고서", "3분기보고서"로 적혀 있다.
_TITLES = (
    (re.compile(r"사업보고서"), Report.ANNUAL),
    (re.compile(r"반기보고서"), Report.HALF),
    (re.compile(r"[13]?분기보고서"), Report.QUARTER),
)

# 공시 본문과 감사보고서만으로 비교하는 방식. 나머지는 XBRL이 있어야 한다.
_BODY_CHECKS = frozenset(
    {
        Check.AUDITED_AMOUNT,
        Check.STATEMENT_UNIT,
        Check.STATEMENT_SCOPE,
        Check.NOTE_UNIT,
        Check.SUMMARY_UNIT,
        Check.PROFIT_RECONCILIATION,
        Check.LINE_RECONCILIATION,
    }
)


def report_kind(report: XbrlReport) -> Report | None:
    """보고서가 스스로 적은 종류. 알 수 없으면 None."""
    compact = "".join((report.metadata.report_type or "").split())
    return next((kind for pattern, kind in _TITLES if pattern.fullmatch(compact)), None)


def not_applicable(report: XbrlReport, rule: Rule) -> Finding | None:
    """규칙을 쓸 수 없는 보고서면 "검증 불가". 쓸 수 있는 보고서면 None."""
    kind = report_kind(report)
    if kind in rule.applies_to.reports:
        if not report.instance_file and rule.check not in _BODY_CHECKS:
            reason = "XBRL 파일이 없어 비교하지 않음"
        elif rule.standard and standard_of(report) is None:
            reason = "회계연도 시작일을 알 수 없어 어느 기준서를 따르는지 정할 수 없음"
        else:
            return None
    elif kind is None:
        # 종류를 모르면 그 보고서에서 확인한 적 없는 규칙을 쓰게 될 수 있다.
        reason = f"보고서 종류를 알 수 없음: {report.metadata.report_type or '표시 없음'}"
    else:
        reason = f"{kind}에는 적용하지 않는 규칙"
    return Finding(
        rule_id=rule.id,
        rule_version=rule.version,
        verdict=Verdict.NOT_VERIFIABLE,
        statement="보고서 전체",
        scope=None,
        period=None,
        total_concept="",
        total_label="전체 항목",
        reason=reason,
    )
