"""규칙 목록을 화면이 쓰는 JSON으로 바꾼다."""

from collections.abc import Iterable
from typing import Any

from worker.verifier.calculation import MISMATCH_VERDICT
from worker.verifier.finding import Verdict
from worker.verifier.rule import Rule


def to_catalog(rules: Iterable[Rule]) -> list[dict[str, Any]]:
    return [
        {
            "id": rule.id,
            "version": rule.version,
            "tier": rule.tier,
            "check": rule.check,
            "description": rule.description,
            # 기준서가 차이를 허용하는 규칙은 등급과 관계없이 "오류"를 내지 않는다.
            "highest": Verdict.POSSIBLE
            if rule.allowed_difference and MISMATCH_VERDICT[rule.tier] is Verdict.ERROR
            else MISMATCH_VERDICT[rule.tier],
            "source": {
                "document": rule.source.document,
                "clause": rule.source.clause,
                "url": str(rule.source.url),
            },
            "validFrom": str(rule.valid_from),
            "validTo": str(rule.valid_to) if rule.valid_to else None,
            # 이 보고서의 이 사업연도까지만 "오류"를 낸다. 그 안에서도 unconfirmedYears는 뺀다.
            "confirmedReports": list(rule.confirmed_reports),
            "confirmedThrough": rule.confirmed_through,
            "unconfirmedYears": [[years.first, years.last] for years in rule.unconfirmed_years],
            "reports": list(rule.applies_to.reports),
        }
        for rule in rules
    ]
