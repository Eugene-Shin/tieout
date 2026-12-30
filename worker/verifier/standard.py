"""공시가 재무제표 표시에 어느 기준서를 따랐는지 정하고, 그 기준서의 규칙만 고른다.

금액의 날짜가 아니라 회계연도 시작일로 정한다. 비교 표시된 전기 금액도 그 공시의 기준을 따른다
(제1118호 문단 C2).
"""

from datetime import date

from worker.parsing.model import XbrlReport
from worker.verifier.calculation import SCOPE_AXIS, SCOPE_MEMBERS
from worker.verifier.rule import Rule, Standard

# 제1118호 문단 C1: 이 날 이후 시작하는 회계연도부터 적용하고, 먼저 적용할 수도 있다.
EFFECTIVE = date(2027, 1, 1)
# 제1118호의 영업손익. 제1001호의 영업이익(dart_OperatingIncomeLoss)과 다른 항목이다.
OPERATING_PROFIT = "ifrs-full_OperatingProfitLossOperating"

_STATEMENT_DIMENSIONS = tuple(frozenset({(SCOPE_AXIS, m)}) for m in SCOPE_MEMBERS.values())


def standard_of(report: XbrlReport) -> Standard | None:
    """알 수 없으면 None. 추측하지 않는다."""
    period = report.metadata.period
    end = period.end if period else max((f.context.period.end for f in report.facts), default=None)
    if end is None:
        return None
    if _reports_new_operating_profit(report, end):
        return Standard.KIFRS_1118
    if period and period.start:
        return Standard.KIFRS_1118 if period.start >= EFFECTIVE else Standard.KIFRS_1001
    return Standard.KIFRS_1001 if end < EFFECTIVE else None


def in_force(report: XbrlReport, rule: Rule) -> bool:
    """이 공시에 쓰는 규칙인지. 기준서를 알 수 없으면 버리지 않고 "검증 불가"로 남긴다."""
    if rule.standard is None:
        return True
    standard = standard_of(report)
    if standard is None:
        return True
    period = report.metadata.period
    start = period.start if period else None
    ended = rule.last_start is not None and start is not None and start > rule.last_start
    return standard is rule.standard and not ended


def _reports_new_operating_profit(report: XbrlReport, end: date) -> bool:
    """당기 손익계산서에 제1118호의 영업손익을 실었는지. 먼저 적용한 회사를 가려낸다."""
    return any(
        fact.concept == OPERATING_PROFIT
        and fact.context.period.end == end
        and fact.context.dimensions in _STATEMENT_DIMENSIONS
        for fact in report.facts
    )
