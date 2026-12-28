"""파싱 결과의 자료형. 값은 원문 그대로 담고, 비교·합산은 하지 않는다."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum


class Scope(StrEnum):
    """재무제표의 연결·별도 구분."""

    CONSOLIDATED = "연결"
    SEPARATE = "별도"


@dataclass(frozen=True, slots=True)
class Period:
    """기간(start~end) 또는 시점(start가 None)."""

    end: date
    start: date | None = None

    def __str__(self) -> str:
        return f"{self.start}~{self.end}" if self.start else str(self.end)


@dataclass(frozen=True, slots=True)
class Context:
    id: str
    entity: str
    period: Period
    dimensions: frozenset[tuple[str, str]]


@dataclass(frozen=True, slots=True)
class Precision:
    """XBRL decimals 속성. digits가 None이면 INF(정확한 값)."""

    digits: int | None


@dataclass(frozen=True, slots=True)
class SourceLocation:
    """사람이 원문을 다시 찾을 수 있는 위치."""

    file: str
    line: int
    context_id: str


@dataclass(frozen=True, slots=True)
class Fact:
    concept: str
    context: Context
    unit: str
    # None은 xsi:nil="true". 값이 없다는 보고이며 0이 아니다.
    value: Decimal | None
    # None은 decimals 속성이 없거나 읽을 수 없음. 오차를 계산할 수 없다.
    precision: Precision | None
    location: SourceLocation


@dataclass(frozen=True, slots=True)
class CalculationItem:
    concept: str
    weight: Decimal


@dataclass(frozen=True, slots=True)
class CalculationRelation:
    """계산 링크베이스의 합계 하나: total = Σ weight × item."""

    role_uri: str
    role_name: str
    scope: Scope | None
    total: str
    items: tuple[CalculationItem, ...]


@dataclass(frozen=True, slots=True)
class XbrlReport:
    entity: str
    instance_file: str
    facts: tuple[Fact, ...]
    relations: tuple[CalculationRelation, ...]
    labels: dict[str, str]

    def label(self, concept: str) -> str:
        return self.labels.get(concept, concept)
