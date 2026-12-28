"""검증 결과. 모든 판정은 원문 위치, 규칙, 재계산 식을 함께 담는다."""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from worker.parsing.model import Period, Scope, SourceLocation


class Verdict(StrEnum):
    CONSISTENT = "일치"
    ERROR = "오류"
    POSSIBLE = "불일치 가능성"
    REVIEW = "검토 필요"
    NOT_VERIFIABLE = "검증 불가"


@dataclass(frozen=True, slots=True)
class Evidence:
    concept: str
    label: str
    weight: Decimal
    value: Decimal
    location: SourceLocation


@dataclass(frozen=True, slots=True)
class Recalculation:
    reported: Decimal
    computed: Decimal
    difference: Decimal
    tolerance: Decimal
    expression: str


@dataclass(frozen=True, slots=True)
class Finding:
    rule_id: str
    rule_version: int
    verdict: Verdict
    statement: str
    scope: Scope | None
    period: Period | None
    total_concept: str
    total_label: str
    reason: str
    recalculation: Recalculation | None = None
    evidence: tuple[Evidence, ...] = ()
    missing: tuple[str, ...] = ()
