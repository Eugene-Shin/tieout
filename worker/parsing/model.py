"""파싱 결과의 자료형. 값은 원문 그대로 담고, 비교·합산은 하지 않는다."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum


class Scope(StrEnum):
    """재무제표의 연결·별도 구분."""

    CONSOLIDATED = "연결"
    SEPARATE = "별도"


class NoteTagging(StrEnum):
    """주석을 XBRL에서 읽을 수 있는지. 없으면 공시 원문(HTML)의 표를 읽어야 한다."""

    DETAILED = "상세"
    ABSENT = "XBRL에 없음"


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
    # 공시에 적힌 항목 이름. 표준 이름으로 바꾼 뒤에도 원문을 찾을 수 있게 남긴다.
    concept: str = ""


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
class TaggedTable:
    """상세 태깅된 주석 표 하나. 어떤 항목과 구성요소가 어느 합계 아래에 있는지 적혀 있다."""

    scope: Scope
    name: str
    # 표에 실린 줄 항목.
    items: frozenset[str]
    # 줄 항목이나 구성요소와 그 바로 아래의 것. 적힌 순서대로다.
    children: dict[str, tuple[str, ...]]
    # 축과 그 기본값. 기본값은 축을 붙이지 않은 금액, 곧 합계를 뜻한다.
    defaults: dict[str, str]


@dataclass(frozen=True, slots=True)
class ReportMetadata:
    """보고서가 스스로 적은 문서 정보. 적혀 있지 않으면 None이다."""

    report_type: str | None
    market: str | None
    period: Period | None
    note_tagging: NoteTagging


@dataclass(frozen=True, slots=True)
class XbrlReport:
    entity: str
    # XBRL 없이 본문만 읽었으면 비어 있다.
    instance_file: str
    facts: tuple[Fact, ...]
    relations: tuple[CalculationRelation, ...]
    labels: dict[str, str]
    # 인스턴스의 접두어 → 이름공간. 택사노미 버전은 이름공간에 들어 있다.
    namespaces: dict[str, str]
    metadata: ReportMetadata
    note_tables: tuple[TaggedTable, ...] = ()
    # (범위, 재무제표, 공시에 적힌 항목 이름)마다 부호를 반대로 보여 주는지. 알 수 없으면 없다.
    display_signs: dict[tuple[Scope, str, str], bool] = field(default_factory=dict)

    def label(self, concept: str) -> str:
        return self.labels.get(concept, concept)
