"""합계 하나를 행으로 풀어 쓴 표. 모델에 보내는 입력과 학습 문제가 함께 쓴다.

표의 값만으로 규칙 엔진을 다시 돌릴 수 있다. 서비스와 학습의 입력이 달라지지 않게 표를 만드는
코드는 여기에만 둔다.
"""

from datetime import date
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field

from worker.parsing.model import (
    CalculationItem,
    CalculationRelation,
    Context,
    Fact,
    NoteTagging,
    Period,
    Precision,
    ReportMetadata,
    Scope,
    SourceLocation,
    XbrlReport,
)
from worker.verifier.calculation import SCOPE_AXIS, SCOPE_MEMBERS, verify_calculations
from worker.verifier.finding import Finding, Recalculation, Verdict
from worker.verifier.interval import Interval, sum_intervals
from worker.verifier.rule import Rule, load_rules

ROOT = Path(__file__).resolve().parents[2]
RULE_ID = "xbrl-calculation-linkbase"
# 표에는 회사나 파일 정보가 없다.
_NAME = "table"


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Line(_Strict):
    concept: str
    label: str
    weight: Decimal
    shown: Decimal
    # XBRL decimals. None이면 정확한 값(INF).
    decimals: int | None
    prior: Decimal | None = None
    other_scope: Decimal | None = None


class SumTable(_Strict):
    scope: Scope
    start: date | None
    end: date
    # 첫 줄이 합계다.
    lines: Annotated[tuple[Line, ...], Field(min_length=2)]

    @property
    def row_ids(self) -> tuple[str, ...]:
        return tuple(row_id(index) for index in range(len(self.lines)))

    def previous(self) -> Self | None:
        """전기 값으로 만든 같은 표. 전기 값이 하나라도 없으면 계산할 수 없다."""
        lines = [
            line.model_copy(update={"shown": line.prior})
            for line in self.lines
            if line.prior is not None
        ]
        if len(lines) < len(self.lines):
            return None
        return self.model_copy(update={"lines": tuple(lines)})

    def finding(self) -> Finding:
        """표에 보이는 값으로 규칙 엔진을 돌린다."""
        context = Context(
            id=_NAME,
            entity=_NAME,
            period=Period(end=self.end, start=self.start),
            dimensions=frozenset({(SCOPE_AXIS, SCOPE_MEMBERS[self.scope])}),
        )
        total, *items = self.lines
        report = XbrlReport(
            entity=_NAME,
            instance_file=_NAME,
            facts=tuple(
                Fact(
                    concept=line.concept,
                    context=context,
                    unit="KRW",
                    value=line.shown,
                    precision=Precision(line.decimals),
                    location=SourceLocation(_NAME, number, context.id),
                )
                for number, line in enumerate(self.lines, start=1)
            ),
            relations=(
                CalculationRelation(
                    role_uri=_NAME,
                    role_name=_NAME,
                    scope=self.scope,
                    total=total.concept,
                    items=tuple(CalculationItem(i.concept, i.weight) for i in items),
                ),
            ),
            labels={},
            # 표에는 택사노미와 문서 정보가 없다. 항목은 이미 표준 이름이다.
            namespaces={},
            metadata=ReportMetadata(None, None, None, NoteTagging.ABSENT),
        )
        (finding,) = verify_calculations(report, calculation_rule())
        return finding

    def recalculation(self) -> Recalculation:
        result = self.finding().recalculation
        if result is None:
            raise ValueError("규칙 엔진이 다시 계산할 수 없는 표다")
        return result

    def is_computed(self, value: Decimal) -> bool:
        """모델이 옮겨 적은 합계가 규칙 엔진이 다시 계산한 값과 같은지."""
        return value == self.recalculation().computed

    def has_error(self) -> bool:
        """규칙 엔진의 판정과 같은 답을 원인을 따지지 않고 빨리 낸다.

        원인을 가릴 때 금액을 수백 번 바꿔 본다. 판정은 부호를 바꿔 보는 계산까지 해서 느리다.
        """
        total, *items = self.lines
        if len({line.concept for line in self.lines}) < len(self.lines):
            return self.finding().verdict is not Verdict.CONSISTENT
        reported = Interval.of(total.shown, Precision(total.decimals))
        added = sum_intervals(
            Interval.of(item.shown, Precision(item.decimals)).scaled(item.weight) for item in items
        )
        return not reported.overlaps(added)


class SumTables:
    """보고서 하나의 합계 판정을 표로 만든다. 전기 값과 연결·별도의 다른 쪽 값을 붙인다."""

    def __init__(self, report: XbrlReport) -> None:
        self._report = report
        scopes = {frozenset({(SCOPE_AXIS, SCOPE_MEMBERS[scope])}): scope for scope in Scope}
        self._facts: dict[SourceLocation, Fact] = {}
        self._values: dict[tuple[Scope, str, Period, str], Decimal] = {}
        for fact in report.facts:
            scope = scopes.get(fact.context.dimensions)
            if scope is not None and fact.value is not None:
                self._facts.setdefault(fact.location, fact)
                # 같은 항목이 여러 번 보고되면 처음 것을 쓴다.
                key = (scope, fact.concept, fact.context.period, fact.unit)
                self._values.setdefault(key, fact.value)

    def of(self, finding: Finding) -> SumTable | None:
        """엔진이 다시 계산하지 못했거나, 표에 보이는 값만으로 같은 계산이 안 되면 None."""
        scope, period = finding.scope, finding.period
        if scope is None or period is None or finding.recalculation is None:
            return None
        other = Scope.SEPARATE if scope is Scope.CONSOLIDATED else Scope.CONSOLIDATED
        before = _year_before(period)
        lines = []
        for item in finding.evidence:
            fact = self._facts[item.location]
            prior = (scope, item.concept, before, fact.unit) if before else None
            lines.append(
                Line(
                    concept=item.concept,
                    label=item.label,
                    weight=item.weight,
                    shown=item.value,
                    decimals=fact.precision.digits if fact.precision else None,
                    prior=self._values.get(prior) if prior else None,
                    other_scope=self._values.get((other, item.concept, period, fact.unit)),
                )
            )
        table = SumTable(scope=scope, start=period.start, end=period.end, lines=tuple(lines))
        return table if table.finding().recalculation == finding.recalculation else None


@cache
def calculation_rule() -> Rule:
    (rule,) = (rule for rule in load_rules(ROOT) if rule.id == RULE_ID)
    return rule


def row_id(index: int) -> str:
    return f"R{index + 1:02d}"


def _year_before(period: Period) -> Period | None:
    try:
        start = period.start and period.start.replace(year=period.start.year - 1)
        return Period(end=period.end.replace(year=period.end.year - 1), start=start)
    except ValueError:  # 2월 29일
        return None
