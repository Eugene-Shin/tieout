"""모델에 묻는 말과 답의 형식. 학습(training/)과 서비스가 함께 쓴다.

문장을 바꾸면 학습한 모델에 처음 보는 입력이 들어가므로 다시 학습해야 한다.
"""

import json
import re
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from typing import Annotated, Self

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    StrictBool,
    StrictStr,
    ValidationError,
    model_validator,
)

from worker.parsing.model import Scope
from worker.verifier.error_cause import UNPLACED, ErrorCause
from worker.verifier.table import Line, SumTable, row_id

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
- 금액 빠뜨림: 금액이 있어야 할 행이 0으로 적혔다.
- 다른 항목 금액을 옮겨 적음: 다른 행의 당기 금액을 이 행에도 그대로 적어 두 행의 금액이 같다. \
row에는 잘못 적힌 쪽을 적는다.
- 소계 갱신 누락: 세부 항목 하나를 더하기 전의 합계를 그대로 적었다. row에는 그 세부 항목을 적는다.
- 목록에 없음: 위의 어느 원인으로도 표의 값을 설명할 수 없다.
- 후보 여럿: 표만으로는 둘 이상의 행이나 원인이 똑같이 성립해 하나로 정할 수 없다.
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
오류가 없으면 has_error는 false, row는 null, cause는 "오류 없음"으로 적는다.
원인이 목록에 없거나 후보가 여럿이면 has_error는 true, row는 null, cause는 "목록에 없음" 또는 \
"후보 여럿"으로 적는다.
오류가 둘 이상이라 차이가 한 행으로 다 설명되지 않으면 표의 값으로 설명되는 행 하나를 적는다."""

_FENCE = re.compile(r"\A```(?:json)?\s*\n(.*?)\n?```\Z", re.DOTALL)


def _number(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, int | str):
        raise ValueError("숫자가 아니다")
    try:
        number = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation as error:
        raise ValueError("숫자가 아니다") from error
    if not number.is_finite():
        raise ValueError("유한한 숫자가 아니다")
    return number


def as_text(value: object) -> str:
    return value if isinstance(value, str) else ""


class Answer(BaseModel):
    model_config = ConfigDict(frozen=True)

    has_error: StrictBool
    row: StrictStr | None
    cause: ErrorCause
    recalculated: Annotated[Decimal, BeforeValidator(_number)]
    evidence: tuple[StrictStr, ...]
    # 채점에 쓰지 않으므로 빠지거나 글이 아니어도 답은 받는다.
    explanation: Annotated[str, BeforeValidator(as_text)] = ""

    @model_validator(mode="after")
    def _agrees_with_itself(self) -> Self:
        """오류가 없다면서 행을 짚는 식의 답은 어느 쪽인지 정할 수 없다."""
        # 목록에 없는 원인은 오류가 있지만 짚을 행이 없다.
        located = self.has_error and self.cause not in UNPLACED
        if located != (self.row is not None) or self.has_error != (
            self.cause is not ErrorCause.NONE
        ):
            raise ValueError("오류 유무와 행, 원인이 서로 맞지 않는다")
        return self


def messages(table: SumTable) -> list[dict[str, str]]:
    result = table.recalculation()
    other = Scope.SEPARATE if table.scope is Scope.CONSOLIDATED else Scope.CONSOLIDATED
    prompt = _TASK.format(
        scope=table.scope,
        other=other,
        table=_table(table.lines, table.scope, other),
        reported=_won(result.reported),
        computed=_won(result.computed),
        difference=_won(result.difference),
        tolerance=_won(result.tolerance),
        previous=_previous(table.previous()),
    )
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]


def read_json(content: str) -> object:
    """JSON 하나만 받는다. 코드 블록으로 감싼 것은 허용하고 앞뒤 설명은 허용하지 않는다."""
    text = content.strip()
    if fenced := _FENCE.match(text):
        text = fenced[1]
    parsed: object = json.loads(text)
    return parsed


def parse(content: str) -> Answer | None:
    try:
        return Answer.model_validate(read_json(content))
    except (ValueError, ValidationError, RecursionError):
        return None


def _previous(table: SumTable | None) -> str:
    if table is None:
        return "전기 값이 빠진 행이 있어 전기 합계는 다시 계산하지 못했다."
    result = table.recalculation()
    return (
        f"전기 합계도 같은 방식으로 다시 계산하면 {_won(result.computed)}"
        f"(보고된 합계 {_won(result.reported)}, 차이 {_won(result.difference)})"
    )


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
