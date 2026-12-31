"""규칙 목록을 화면이 쓰는 JSON으로 바꾼다."""

from collections.abc import Iterable
from datetime import timedelta
from typing import Any

from worker.verifier.calculation import MISMATCH_VERDICT
from worker.verifier.finding import Verdict
from worker.verifier.rule import Rule, Standard
from worker.verifier.standard import EFFECTIVE


def to_catalog(rules: Iterable[Rule]) -> list[dict[str, Any]]:
    return [
        {
            "id": rule.id,
            "version": rule.version,
            "tier": rule.tier,
            "check": rule.check,
            "description": rule.description,
            "highest": _highest(rule),
            "source": {
                "document": rule.source.document,
                "clause": rule.source.clause,
                "url": str(rule.source.url),
            },
            "standard": rule.standard,
            # standard가 있으면 이 날짜는 금액의 날짜가 아니라 회계연도의 시작일이다.
            **_validity(rule),
            # 이 보고서의 이 사업연도까지만 "오류"를 낸다. 그 안에서도 unconfirmedYears는 뺀다.
            "confirmedReports": list(rule.confirmed_reports),
            "confirmedThrough": rule.confirmed_through,
            "unconfirmedYears": [[years.first, years.last] for years in rule.unconfirmed_years],
            "reports": list(rule.applies_to.reports),
        }
        for rule in rules
    ]


def _highest(rule: Rule) -> Verdict:
    """기준서가 차이를 허용하거나, 확인을 통과한 사업연도가 없으면 "오류"를 내지 않는다."""
    verdict = MISMATCH_VERDICT[rule.tier]
    if verdict is not Verdict.ERROR:
        return verdict
    years = range(rule.valid_from.year, (rule.confirmed_through or 0) + 1)
    confirmed = any(
        not any(held.first <= year <= held.last for held in rule.unconfirmed_years)
        for year in years
    )
    return Verdict.POSSIBLE if rule.allowed_difference or not confirmed else verdict


def _validity(rule: Rule) -> dict[str, str | None]:
    """기준서에 매인 규칙은 비교하는 금액의 날짜가 아니라 회계연도로 보인다."""
    first, last = rule.valid_from, rule.valid_to
    if rule.standard is Standard.KIFRS_1118:
        first, last = EFFECTIVE, rule.last_start
    elif rule.standard is Standard.KIFRS_1001:
        last = EFFECTIVE - timedelta(days=1)
    return {"validFrom": str(first), "validTo": str(last) if last else None}
