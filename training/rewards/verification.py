"""원인 추정의 보상. 숫자와 판정은 문제를 규칙 엔진으로 다시 돌려 얻는다(유진 승인, 12-29).

| 구성 | 보상 |
|---|---|
| 잘못 적힌 행이 맞음 | +1 |
| 행이 맞고 원인도 맞음 | +1 |
| "목록에 없음"·"후보 여럿" 문제에서 그것을 고름 | +2 |
| 정상인 표를 "오류 없음"이라고 함 | +2 |
| 표에 없는 행을 적음 | -1 |
| 다시 계산한 합계를 표에서 옮겨 적지 않음 | -1 |
| 그 행에 성립하지 않는 원인(서비스와 같은 is_supported 확인 실패) | -1 |
| 정상인 표를 오류라고 함 | -2 |
| 형식 위반 | 전체 0 |

오류 유무와 재계산은 서비스에서 코드가 하므로 맞혀도 점수를 주지 않는다. 서비스는 합계가 맞지
않는 표만 모델에 묻는다. 원인 설명 문장은 점수에 넣지 않는다.
"""

import json
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import mean
from typing import Any, Protocol

from training.problem import Cause, Problem
from worker.harness.prompt import parse
from worker.verifier.error_cause import UNPLACED
from worker.verifier.two_errors import is_supported

MAX_REWARD = 2


@dataclass(frozen=True, slots=True)
class Score:
    well_formed: bool
    detected: bool = False
    located: bool = False
    cause: bool = False
    recalculated: bool = False
    invented_row: bool = False
    impossible: bool = False
    false_alarm: bool = False
    # 행을 짚지 않고 맞히는 답(목록에 없음, 오류 없음).
    unplaced: bool = False

    @property
    def reward(self) -> int:
        gained = 2 if self.unplaced else self.located + (self.located and self.cause)
        lost = self.invented_row + (not self.recalculated) + self.impossible
        return gained - lost - 2 * self.false_alarm if self.well_formed else 0


def score(problem: Problem, content: str) -> Score:
    answer = parse(content)
    if answer is None:
        return Score(well_formed=False)
    has_error = problem.has_error()
    cited = {*answer.evidence, *([answer.row] if answer.row is not None else [])}
    checked = has_error and answer.row is not None and answer.row in problem.row_ids
    unplaced = answer.cause is problem.cause and problem.cause in {*UNPLACED, Cause.NONE}
    return Score(
        well_formed=True,
        detected=answer.has_error == has_error,
        located=has_error and answer.row in problem.rows,
        cause=answer.cause is problem.cause,
        recalculated=answer.recalculated == problem.recalculation().computed,
        invented_row=not cited <= set(problem.row_ids),
        impossible=checked and not is_supported(problem, answer.cause, answer.row or ""),
        false_alarm=answer.has_error and not has_error,
        unplaced=unplaced,
    )


def solved(problem: Problem, result: Score) -> bool:
    """받을 수 있는 점수를 모두 받았다. 난이도 필터와 풀이 예시가 쓴다."""
    return result.reward == MAX_REWARD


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
