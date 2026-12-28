"""학습 문제: 합계 하나를 검증한 표와 정답. 정답은 오류 주입기가 정한다.

모델에 보내는 입력은 서비스와 같다. 코드가 뽑은 항목 표에 규칙 엔진의 계산 결과를 붙인다.
"""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from enum import StrEnum
from functools import cache
from pathlib import Path
from typing import Annotated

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
from worker.verifier.rule import Rule, load_rules

ROOT = Path(__file__).resolve().parents[1]
RULE_ID = "xbrl-calculation-linkbase"

SYSTEM_PROMPT = (
    "너는 상장사 공시의 숫자 불일치를 검토하는 도구의 일부다. 주어진 표와 규칙만 근거로 답한다. "
    "표에 없는 행이나 숫자를 만들지 않는다. "
    "답은 요구한 형식의 JSON 객체 하나만 출력하고 다른 말을 붙이지 않는다."
)

_TASK = """아래 표는 한 상장사의 {scope} 재무제표 합계 하나를 규칙 엔진이 검증한 것이다. \
첫 행이 합계이고 나머지가 세부 항목이다. 계산은 코드가 이미 했으니 다시 하지 않아도 된다.
표에 오류가 많아야 하나 있다. 오류가 있는지, 있다면 어느 행이고 원인이 무엇인지 고른다.

원인:
- 단위 착오: 금액이 1,000배 크거나 작게 적혔다.
- 전기 수치 복사: 당기 칸에 전기 값이 적혔다.
- 자릿수 전치: 이웃한 두 숫자의 자리가 바뀌었다.
- 부호 오류: 양수와 음수가 뒤바뀌었다.
- 연결·별도 혼용: {scope} 칸에 {other} 값이 적혔다.
- 잘못된 계산식: 금액은 맞는데 XBRL 계산식이 더할 항목을 빼도록, 또는 뺄 항목을 더하도록 \
정해 두었다. 같은 계산식을 쓰는 전기 합계도 맞지 않는다.
- 항목 이름을 잘못 붙임: 두 행의 당기 금액이 서로 바뀌어 다른 항목 이름에 붙었다. \
row에는 둘 중 한 행을 적는다.
- 오류 없음: 차이가 허용 오차 안에 있다.

{table}

보고된 합계: {reported}
다시 계산한 합계: {computed}
차이(보고 - 재계산): {difference}
허용 오차: ±{tolerance}
{previous}

필요한 단서만 확인하고 짧게 생각한 뒤 답한다.
출력 형식: {{"has_error": true 또는 false, "row": "<잘못 적힌 행 번호>", "cause": "<원인>", \
"recalculated": "<다시 계산한 합계>", "evidence": ["<근거로 본 행 번호>"], \
"explanation": "<근거 한 문장>"}}
오류가 없으면 has_error는 false, row는 null, cause는 "오류 없음"으로 적는다."""


class Cause(StrEnum):
    UNIT = "단위 착오"
    PRIOR = "전기 수치 복사"
    TRANSPOSED = "자릿수 전치"
    SIGN = "부호 오류"
    SCOPE = "연결·별도 혼용"
    FORMULA = "잘못된 계산식"
    LABEL = "항목 이름을 잘못 붙임"
    NONE = "오류 없음"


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


class Problem(_Strict):
    id: str
    corp_code: str
    rcept_no: str
    scope: Scope
    start: date | None
    end: date
    # 첫 줄이 합계다.
    lines: Annotated[tuple[Line, ...], Field(min_length=2)]
    cause: Cause = Cause.NONE
    row: str | None = None
    # 두 행의 이름이 뒤바뀐 경우 나머지 한 행.
    partner: str | None = None
    # 오류를 심기 전의 값.
    original: Decimal | None = None

    @property
    def row_ids(self) -> tuple[str, ...]:
        return tuple(row_id(index) for index in range(len(self.lines)))

    @property
    def rows(self) -> tuple[str, ...]:
        """정답으로 받는 행."""
        return tuple(row for row in (self.row, self.partner) if row is not None)

    def previous(self) -> "Problem | None":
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
            id="problem",
            entity=self.corp_code,
            period=Period(end=self.end, start=self.start),
            dimensions=frozenset({(SCOPE_AXIS, SCOPE_MEMBERS[self.scope])}),
        )
        total, *items = self.lines
        report = XbrlReport(
            entity=self.corp_code,
            instance_file=self.id,
            facts=tuple(
                Fact(
                    concept=line.concept,
                    context=context,
                    unit="KRW",
                    value=line.shown,
                    precision=Precision(line.decimals),
                    location=SourceLocation(self.id, number, context.id),
                )
                for number, line in enumerate(self.lines, start=1)
            ),
            relations=(
                CalculationRelation(
                    role_uri=self.id,
                    role_name=self.id,
                    scope=self.scope,
                    total=total.concept,
                    items=tuple(CalculationItem(i.concept, i.weight) for i in items),
                ),
            ),
            labels={},
            # 문제의 표에는 택사노미와 문서 정보가 없다. 항목은 이미 표준 이름이다.
            namespaces={},
            metadata=ReportMetadata(None, None, None, NoteTagging.ABSENT),
        )
        (finding,) = verify_calculations(report, _rule())
        return finding

    def recalculation(self) -> Recalculation:
        result = self.finding().recalculation
        if result is None:
            raise ValueError(f"{self.id}: 규칙 엔진이 다시 계산할 수 없는 문제다")
        return result

    def has_error(self) -> bool:
        return self.finding().verdict is not Verdict.CONSISTENT

    def messages(self) -> list[dict[str, str]]:
        result = self.recalculation()
        other = Scope.SEPARATE if self.scope is Scope.CONSOLIDATED else Scope.CONSOLIDATED
        prompt = _TASK.format(
            scope=self.scope,
            other=other,
            table=_table(self.lines, self.scope, other),
            reported=_won(result.reported),
            computed=_won(result.computed),
            difference=_won(result.difference),
            tolerance=_won(result.tolerance),
            previous=_previous(self.previous()),
        )
        return [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ]


def _previous(problem: Problem | None) -> str:
    if problem is None:
        return "전기 값이 빠진 행이 있어 전기 합계는 다시 계산하지 못했다."
    result = problem.recalculation()
    return (
        f"전기 합계도 같은 방식으로 다시 계산하면 {_won(result.computed)}"
        f"(보고된 합계 {_won(result.reported)}, 차이 {_won(result.difference)})"
    )


def row_id(index: int) -> str:
    return f"R{index + 1:02d}"


def load_problems(path: Path) -> tuple[Problem, ...]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return tuple(Problem.model_validate_json(line) for line in lines if line)


def save_problems(path: Path, problems: Sequence[Problem]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(f"{problem.model_dump_json()}\n" for problem in problems)
    path.write_text(text, encoding="utf-8")


@cache
def _rule() -> Rule:
    (rule,) = (rule for rule in load_rules(ROOT) if rule.id == RULE_ID)
    return rule


def _table(lines: Sequence[Line], scope: Scope, other: Scope) -> str:
    rows = [
        ("행", "구분", "항목", f"당기({scope})", f"전기({scope})", f"당기({other})"),
        ("---",) * 6,
    ]
    for index, line in enumerate(lines):
        role = "합계" if index == 0 else "더하는 항목" if line.weight > 0 else "빼는 항목"
        values = (_won(line.shown), _won(line.prior), _won(line.other_scope))
        rows.append((row_id(index), role, line.label, *values))
    return "\n".join(f"| {' | '.join(row)} |" for row in rows)


def _won(value: Decimal | None) -> str:
    if value is None:
        return "-"
    whole = value.to_integral_value()
    return f"{whole:,f}" if value == whole else f"{value.normalize():,f}"
