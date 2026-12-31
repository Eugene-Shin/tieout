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


class Cause(StrEnum):
    """불일치의 원인. 이유 문장을 고쳐도 분류가 바뀌지 않게 따로 남긴다."""

    AMOUNT = "금액"
    UNIT = "단위"
    SCOPE = "연결·별도"
    SIGN = "부호"
    RELATION = "계산식"
    LABEL = "이름·열"
    XBRL_VALUE = "XBRL 값"
    COVERAGE = "범위·표시 차이"
    PERIOD = "기간"


class Hold(StrEnum):
    """ "오류"를 "불일치 가능성"으로 낮춘 까닭이 공시의 사업연도나 보고서 종류일 때."""

    NEW_YEAR = "확인 전인 사업연도"
    FAILED_YEAR = "오탐 검사를 통과하지 못한 사업연도"
    UNKNOWN_YEAR = "사업연도를 알 수 없음"
    UNCHECKED_REPORT = "오탐 검사를 하지 않은 보고서 종류"


class Group(StrEnum):
    """화면에서 나눠 보여 주는 묶음."""

    AMOUNT = "금액 의심"
    XBRL = "XBRL 입력 문제"
    CHECK = "확인 필요"


_AMOUNT_CAUSES = frozenset({Cause.AMOUNT, Cause.UNIT, Cause.SCOPE})
_XBRL_CAUSES = frozenset({Cause.SIGN, Cause.RELATION, Cause.LABEL, Cause.XBRL_VALUE})


@dataclass(frozen=True, slots=True)
class Evidence:
    concept: str
    label: str
    weight: Decimal
    value: Decimal
    location: SourceLocation
    # 부호를 떼고 비교한 금액이 원문에 적힌 값. 판정에는 쓰지 않고 화면에만 보인다.
    printed: Decimal | None = None


@dataclass(frozen=True, slots=True)
class TablePlace:
    """검증하지 못한 표의 이름과 자리."""

    label: str
    location: SourceLocation


@dataclass(frozen=True, slots=True)
class Recalculation:
    reported: Decimal
    computed: Decimal
    difference: Decimal
    tolerance: Decimal
    expression: str


@dataclass(frozen=True, slots=True)
class Coverage:
    """두 문서가 담은 범위의 차이를 줄을 더해 설명한 것. 판정에는 쓰지 않는다."""

    note: str
    evidence: tuple[Evidence, ...] = ()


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
    # 여러 표를 이유마다 하나로 센 검증 불가에서, 그 표들.
    tables: tuple[TablePlace, ...] = ()
    # 일치와 검증 불가에는 없다.
    cause: Cause | None = None
    coverage: Coverage | None = None
    hold: Hold | None = None

    def __post_init__(self) -> None:
        mismatch = self.verdict not in (Verdict.CONSISTENT, Verdict.NOT_VERIFIABLE)
        if mismatch != (self.cause is not None):
            raise ValueError(f"불일치 판정에만 원인을 적는다: {self.verdict}, {self.cause}")

    @property
    def group(self) -> Group | None:
        if self.cause is None:
            return None
        if self.cause in _XBRL_CAUSES:
            return Group.XBRL
        # D등급은 두 금액이 같아야 한다는 근거가 없어 금액이 틀렸다고 의심하지 않는다.
        if self.cause in _AMOUNT_CAUSES and self.verdict is not Verdict.REVIEW:
            return Group.AMOUNT
        return Group.CHECK
