"""rules/ 의 YAML 규칙을 읽는다. 출처나 테스트가 없는 규칙은 로드하지 않는다."""

from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints, model_validator

from worker.parsing.model import Scope

NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class RuleError(ValueError):
    """규칙 파일이 편입 조건을 지키지 않았다."""


class Tier(StrEnum):
    A = "A"
    B = "B"
    C = "C"
    D = "D"


class Check(StrEnum):
    """규칙이 쓰는 검증 방식. 구현은 verifier/ 안에 있다."""

    CALCULATION_LINKBASE = "calculation_linkbase"
    CROSS_STATEMENT = "cross_statement"
    NOTE_AMOUNT = "note_amount"
    SOURCE_AMOUNT = "source_amount"
    AUDITED_AMOUNT = "audited_amount"
    STATEMENT_UNIT = "statement_unit"
    STATEMENT_SCOPE = "statement_scope"
    NOTE_UNIT = "note_unit"
    SUMMARY_UNIT = "summary_unit"
    PROFIT_RECONCILIATION = "profit_reconciliation"
    PROFIT_STATEMENT = "profit_statement"
    LINE_RECONCILIATION = "line_reconciliation"
    KISA_INVESTMENT_RATIO = "kisa_investment_ratio"
    KISA_STAFF_RATIO = "kisa_staff_ratio"
    KISA_CERTIFICATE_LENGTH = "kisa_certificate_length"
    KISA_CERTIFICATE_YEAR = "kisa_certificate_year"


class ToleranceMethod(StrEnum):
    ROUND_TO_NEAREST = "xbrl_calculation_1_1_round_to_nearest"
    ONE_DECIMAL = "one_decimal_unit"
    LAST_DIGIT = "last_reported_digit_unit"
    THREE_DAYS = "three_days"
    NONE = "none"


class Report(StrEnum):
    ANNUAL = "사업보고서"
    HALF = "반기보고서"
    QUARTER = "분기보고서"
    SECURITY = "정보보호 공시"


class Standard(StrEnum):
    """재무제표 표시 기준서. 회계연도에 따라 둘 가운데 하나만 쓴다."""

    KIFRS_1001 = "제1001호"
    KIFRS_1118 = "제1118호"


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Source(_Strict):
    document: NonEmpty
    clause: NonEmpty
    url: HttpUrl


class Tolerance(_Strict):
    method: ToleranceMethod
    source: Source


class AppliesTo(_Strict):
    # 비어 있으면 연결·별도 구분이 없는 공시.
    scopes: tuple[Scope, ...]
    reports: Annotated[tuple[Report, ...], Field(min_length=1)]
    # 비어 있으면 모든 택사노미 버전.
    taxonomies: tuple[NonEmpty, ...] = ()


class StatementItem(_Strict):
    """재무제표 한 곳의 값."""

    statement: NonEmpty
    concept: NonEmpty
    # 자본변동표의 자본 구성요소 열. 없으면 차원이 붙지 않은 본문 값.
    component: NonEmpty | None = None


class CompareAt(StrEnum):
    """오른쪽 값을 읽는 시점."""

    SAME = "same"
    PRIOR_CLOSING = "prior_closing"


class Link(_Strict):
    """서로 같아야 하는 두 값: left = right."""

    name: NonEmpty
    left: StatementItem
    right: StatementItem
    right_at: CompareAt = CompareAt.SAME
    # left가 기간 끝 시점으로 태깅된 경우, 기간의 시작일을 알려 주는 항목.
    period_from: NonEmpty | None = None
    # 비어 있으면 규칙이 다루는 모든 범위. 별도재무제표에 없는 항목은 연결로 좁힌다.
    scopes: tuple[Scope, ...] = ()
    # 회사에 따라 left가 함께 담을 수 있는 right 쪽 재무제표의 다른 줄.
    may_include: tuple[NonEmpty, ...] = ()
    # 공시 본문의 두 재무제표에서 이 항목을 부르는 이름. 있으면 본문과 대조해야 "오류"로 확정한다.
    body_labels: tuple[NonEmpty, ...] = ()


class AllowedDifference(_Strict):
    """기준서가 허용하는 차이. 있으면 불일치를 오류로 확정하지 않는다."""

    reason: NonEmpty
    source: Source


class RuleTests(_Strict):
    """저장소 루트 기준 경로."""

    valid: NonEmpty
    violation: NonEmpty


class YearRange(_Strict):
    """first부터 last까지의 사업연도. 양 끝을 포함한다."""

    first: int
    last: int

    @model_validator(mode="after")
    def _is_ordered(self) -> Self:
        if self.last < self.first:
            raise ValueError("last가 first보다 빠르다")
        return self


class Rule(_Strict):
    id: NonEmpty
    version: Annotated[int, Field(ge=1)]
    description: NonEmpty
    tier: Tier
    check: Check
    source: Source
    # 비교하는 금액의 날짜.
    valid_from: date
    valid_to: date | None = None
    # 이 기준서를 따르는 공시에만 쓴다. 없으면 기준서와 관계없이 쓴다(standard.py).
    standard: Standard | None = None
    # 마지막으로 적용하는 회계연도의 시작일.
    last_start: date | None = None
    # "오류"를 내도 되는 마지막 사업연도. A·B등급에는 반드시 있다. 그 뒤 연도는 새 공시로
    # 확인한 다음 올린다.
    confirmed_through: int | None = None
    # 오탐 검사를 통과한 보고서 종류. A·B등급에는 반드시 있다. 다른 종류에서는 "오류"를 내지 않는다.
    confirmed_reports: tuple[Report, ...] = ()
    # confirmed_through까지의 연도 가운데 오탐 검사를 통과하지 못한 사업연도.
    unconfirmed_years: tuple[YearRange, ...] = ()
    tolerance: Tolerance
    applies_to: AppliesTo
    links: tuple[Link, ...] = ()
    allowed_difference: AllowedDifference | None = None
    # 다음 기간 초에 전기 말 금액을 소급 조정하는 항목. 한 표에만 반영되면 두 표가 달라진다.
    restated_by: tuple[NonEmpty, ...] = ()
    tests: RuleTests

    @model_validator(mode="after")
    def _period_is_ordered(self) -> Self:
        if self.valid_to is not None and self.valid_to < self.valid_from:
            raise ValueError("valid_to가 valid_from보다 빠르다")
        return self

    @model_validator(mode="after")
    def _last_start_needs_a_standard(self) -> Self:
        if self.last_start is not None and self.standard is None:
            raise ValueError("last_start는 standard가 있는 규칙에만 쓴다")
        return self

    @model_validator(mode="after")
    def _links_match_check(self) -> Self:
        if bool(self.links) != (self.check is Check.CROSS_STATEMENT):
            raise ValueError("links는 cross_statement 규칙에만, 반드시 있어야 한다")
        return self

    @model_validator(mode="after")
    def _confirming_tiers_say_where_they_were_checked(self) -> Self:
        checked = self.confirmed_through is not None and self.confirmed_reports
        if self.tier in (Tier.A, Tier.B) and not checked:
            raise ValueError("A·B등급에는 confirmed_through와 confirmed_reports가 있어야 한다")
        return self

    def is_valid_on(self, day: date) -> bool:
        return self.valid_from <= day and (self.valid_to is None or day <= self.valid_to)


def load_rule(path: Path, root: Path) -> Rule:
    try:
        rule = Rule.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (yaml.YAMLError, ValueError) as error:
        raise RuleError(f"{path.name}: {error}") from error
    for test_path in (rule.tests.valid, rule.tests.violation):
        if not (root / test_path).is_file():
            raise RuleError(f"{path.name}: 테스트 사례 파일이 없다: {test_path}")
    return rule


def load_rules(root: Path) -> tuple[Rule, ...]:
    rules = tuple(load_rule(path, root) for path in sorted((root / "rules").glob("*.yaml")))
    ids = [rule.id for rule in rules]
    if len(ids) != len(set(ids)):
        raise RuleError("규칙 id가 겹친다")
    return rules
