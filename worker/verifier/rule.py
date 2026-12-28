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
    KISA_INVESTMENT_RATIO = "kisa_investment_ratio"
    KISA_STAFF_RATIO = "kisa_staff_ratio"


class ToleranceMethod(StrEnum):
    ROUND_TO_NEAREST = "xbrl_calculation_1_1_round_to_nearest"
    ONE_DECIMAL = "one_decimal_unit"
    LAST_DIGIT = "last_reported_digit_unit"


class Report(StrEnum):
    ANNUAL = "사업보고서"
    HALF = "반기보고서"
    QUARTER = "분기보고서"
    SECURITY = "정보보호 공시"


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


class RuleTests(_Strict):
    """저장소 루트 기준 경로."""

    valid: NonEmpty
    violation: NonEmpty


class Rule(_Strict):
    id: NonEmpty
    version: Annotated[int, Field(ge=1)]
    description: NonEmpty
    tier: Tier
    check: Check
    source: Source
    valid_from: date
    valid_to: date | None = None
    tolerance: Tolerance
    applies_to: AppliesTo
    tests: RuleTests

    @model_validator(mode="after")
    def _period_is_ordered(self) -> Self:
        if self.valid_to is not None and self.valid_to < self.valid_from:
            raise ValueError("valid_to가 valid_from보다 빠르다")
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
