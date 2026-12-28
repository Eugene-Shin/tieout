"""검증 우선 RL의 보상. 숫자와 판정은 문제를 규칙 엔진으로 다시 돌려 얻는다.

| 구성 | 보상 |
|---|---|
| 오류 유무가 맞음 | +1 |
| 오류가 있는 문제에서 잘못 적힌 행이 맞음 | +1 |
| 재계산 값이 규칙 엔진 값과 같음 | +1 |
| 표에 없는 행을 인용함 | -1 |
| 정상인 표를 오류라고 함 | -2 |
| 형식 위반 | 전체 0 |

원인은 맞았는지 기록만 한다. 원인 설명은 그다음 단계인 생성 RL에서 보상에 넣는다.
"""

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from statistics import mean
from typing import Annotated, Any, Protocol, Self

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    StrictBool,
    StrictStr,
    ValidationError,
    model_validator,
)

from training.problem import Cause, Problem

_FENCE = re.compile(r"\A```(?:json)?\s*\n(.*?)\n?```\Z", re.DOTALL)
MAX_REWARD = 3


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


class Answer(BaseModel):
    model_config = ConfigDict(frozen=True)

    has_error: StrictBool
    row: StrictStr | None
    cause: Cause
    recalculated: Annotated[Decimal, BeforeValidator(_number)]
    evidence: tuple[StrictStr, ...]

    @model_validator(mode="after")
    def _agrees_with_itself(self) -> Self:
        """오류가 없다면서 행을 짚는 식의 답은 어느 쪽인지 정할 수 없다."""
        if self.has_error != (self.row is not None) or self.has_error != (
            self.cause is not Cause.NONE
        ):
            raise ValueError("오류 유무와 행, 원인이 서로 맞지 않는다")
        return self


@dataclass(frozen=True, slots=True)
class Score:
    well_formed: bool
    detected: bool = False
    located: bool = False
    recalculated: bool = False
    invented_row: bool = False
    false_alarm: bool = False
    # 보상에 넣지 않는다.
    cause: bool = False

    @property
    def reward(self) -> int:
        gained = self.detected + self.located + self.recalculated
        return gained - self.invented_row - 2 * self.false_alarm


def parse(content: str) -> Answer | None:
    """JSON 객체 하나만 받는다. 코드 블록으로 감싼 것은 허용하고 앞뒤 설명은 허용하지 않는다."""
    text = content.strip()
    if fenced := _FENCE.match(text):
        text = fenced[1]
    try:
        return Answer.model_validate(json.loads(text))
    except (ValueError, ValidationError, RecursionError):
        return None


def score(problem: Problem, content: str) -> Score:
    answer = parse(content)
    if answer is None:
        return Score(well_formed=False)
    has_error = problem.has_error()
    cited = {*answer.evidence, *([answer.row] if answer.row is not None else [])}
    return Score(
        well_formed=True,
        detected=answer.has_error == has_error,
        located=has_error and answer.row in problem.rows,
        recalculated=answer.recalculated == problem.recalculation().computed,
        invented_row=not cited <= set(problem.row_ids),
        false_alarm=answer.has_error and not has_error,
        cause=answer.cause is problem.cause,
    )


def solved(problem: Problem, result: Score) -> bool:
    """오류 유무와 위치를 모두 맞혔다. 난이도 필터가 쓴다."""
    return result.detected and (result.located or not problem.has_error())


class TrainerState(Protocol):
    """transformers.TrainerState에서 쓰는 부분."""

    global_step: int


class RewardFunction:
    """TRL의 보상 함수. 응답마다 채점 결과를 파일에 남긴다."""

    # TRL이 기록에 쓰는 이름.
    __name__ = "verification"

    def __init__(self, log: Path) -> None:
        self._log = log

    def __call__(
        self,
        completions: Sequence[Sequence[dict[str, Any]]],
        problem: Sequence[str],
        completion_ids: Sequence[Sequence[int]] | None = None,
        log_metric: Callable[[str, float], None] | None = None,
        trainer_state: TrainerState | None = None,
        **_: object,
    ) -> list[float]:
        problems = [Problem.model_validate_json(text) for text in problem]
        # 생각이 길어 잘리면 답이 없을 수 있다.
        contents = [str(turns[-1].get("content") or "") for turns in completions]
        scores = [score(p, text) for p, text in zip(problems, contents, strict=True)]
        lengths = [len(ids) for ids in completion_ids or [()] * len(scores)]
        step = trainer_state.global_step if trainer_state else 0
        self._record(step, problems, contents, scores, lengths)
        if log_metric is not None:
            log_metric("형식 맞음", mean(s.well_formed for s in scores))
            log_metric("오류 유무 맞음", mean(s.detected for s in scores))
            log_metric("정상을 오류로 봄", mean(s.false_alarm for s in scores))
            log_metric("원인 맞음", mean(s.cause for s in scores))
        return [float(s.reward) for s in scores]

    def _record(
        self,
        step: int,
        problems: Sequence[Problem],
        contents: Sequence[str],
        scores: Sequence[Score],
        lengths: Sequence[int],
    ) -> None:
        self._log.parent.mkdir(parents=True, exist_ok=True)
        with self._log.open("a", encoding="utf-8") as file:
            for p, content, result, tokens in zip(problems, contents, scores, lengths, strict=True):
                row = asdict(result) | {
                    "step": step,
                    "id": p.id,
                    "reward": result.reward,
                    "solved": solved(p, result),
                    "tokens": tokens,
                    "content": content,
                }
                file.write(json.dumps(row, ensure_ascii=False) + "\n")
