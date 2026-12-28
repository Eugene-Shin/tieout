"""항목 매핑의 보상.

| 답 | 보상 |
|---|---|
| 정답(짝이 없는 문제에서 "해당 없음"을 고른 것 포함) | +1 |
| 짝이 있는데 "해당 없음"을 고름 | 0 |
| 틀린 줄을 고름 | -1 |
| 형식 위반, 후보에 없는 번호 | -1 |

틀린 짝은 엉뚱한 금액을 비교하게 만들지만, 놓친 짝은 "검증 불가"로 남을 뿐이다. 그래서 확실하지
않으면 고르지 않는 쪽이 낫게 한다.
"""

import json
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import mean
from typing import Any

from training.mapping import MappingProblem
from training.rewards.verification import TrainerState
from worker.harness.mapping import parse


@dataclass(frozen=True, slots=True)
class MappingScore:
    well_formed: bool
    correct: bool = False
    # 짝이 있는데 "해당 없음"을 골랐다.
    missed: bool = False

    @property
    def reward(self) -> int:
        return 1 if self.correct else 0 if self.missed else -1


def score(problem: MappingProblem, content: str) -> MappingScore:
    answer = parse(problem.question, content)
    if answer is None:
        return MappingScore(well_formed=False)
    correct = answer.match == problem.match
    return MappingScore(True, correct, missed=not correct and answer.match is None)


class MappingRewardFunction:
    """TRL의 보상 함수. 응답마다 채점 결과를 파일에 남긴다."""

    # TRL이 기록에 쓰는 이름.
    __name__ = "mapping"

    def __init__(self, log: Path) -> None:
        self._log = log

    def __call__(
        self,
        completions: Sequence[Sequence[dict[str, Any]]],
        problem: Sequence[str],
        log_metric: Callable[[str, float], None] | None = None,
        trainer_state: TrainerState | None = None,
        **_: object,
    ) -> list[float]:
        problems = [MappingProblem.model_validate_json(text) for text in problem]
        # 생각이 길어 잘리면 답이 없을 수 있다.
        contents = [str(turns[-1].get("content") or "") for turns in completions]
        scores = [score(p, text) for p, text in zip(problems, contents, strict=True)]
        step = trainer_state.global_step if trainer_state else 0
        self._log.parent.mkdir(parents=True, exist_ok=True)
        with self._log.open("a", encoding="utf-8") as file:
            for p, content, result in zip(problems, contents, scores, strict=True):
                row = asdict(result) | {
                    "step": step,
                    "id": p.id,
                    "kind": p.kind,
                    "reward": result.reward,
                    "content": content,
                }
                file.write(json.dumps(row, ensure_ascii=False) + "\n")
        if log_metric is not None:
            log_metric("형식 맞음", mean(s.well_formed for s in scores))
            log_metric("짝 맞음", mean(s.correct for s in scores))
            log_metric("짝을 놓침", mean(s.missed for s in scores))
        return [float(s.reward) for s in scores]
