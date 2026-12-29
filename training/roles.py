"""한 모델에 여러 일을 함께 학습한다. 문제마다 역할을 붙이고 채점과 평가를 역할별로 한다.

역할을 더하려면 Role에 이름을 넣고 _load, _grade, MAX_REWARD에 한 줄씩 더한다.
"""

import json
import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from statistics import mean
from typing import Any

from training.mapping import MappingProblem, load_mapping
from training.problem import Problem, load_problems
from training.rewards import mapping, verification
from training.rewards.verification import TrainerState


class Role(StrEnum):
    CAUSE = "원인 추정"
    MAPPING = "항목 매핑"


# 역할마다 최고 보상. 보상을 이것으로 나눠 역할끼리 크기를 맞춘다.
MAX_REWARD = {Role.CAUSE: verification.MAX_REWARD, Role.MAPPING: 1}


@dataclass(frozen=True, slots=True)
class Task:
    role: Role
    id: str
    corp_code: str
    messages: list[dict[str, str]]
    # 채점에 쓰는 문제 원본(JSON).
    problem: str


@dataclass(frozen=True, slots=True)
class Graded:
    reward: float
    solved: bool
    # 채점 세부. group은 역할 안의 유형(원인, 매핑 종류)으로 유형별 집계에 쓴다.
    record: dict[str, Any]


def is_example(row: Mapping[str, Any]) -> bool:
    """풀이 예시로 쓸 답: 끝까지 썼고 받을 수 있는 점수를 모두 받았다."""
    return bool(row["finished"] and row["solved"])


def load_tasks(role: Role, path: Path) -> tuple[Task, ...]:
    return tuple(
        Task(role, p.id, p.corp_code, p.messages(), p.model_dump_json()) for p in _load[role](path)
    )


def grade(role: Role, problem: str, content: str) -> Graded:
    """역할의 채점 결과. 보상은 최고 보상으로 나눈 값이다."""
    return _grade[role](problem, content)


def mix(
    tasks: Mapping[Role, Sequence[Task]], shares: Mapping[Role, float], rng: random.Random
) -> list[Task]:
    """역할별 문제를 비율대로 뽑아 섞는다. 가장 모자라는 역할에 맞춰 전체 수를 정한다."""
    total = min(len(tasks[role]) / share for role, share in shares.items() if share > 0)
    mixed = [
        task
        for role, share in shares.items()
        for task in rng.sample(list(tasks[role]), min(len(tasks[role]), round(total * share)))
    ]
    rng.shuffle(mixed)
    return mixed


def weighted(means: Mapping[Role, float], shares: Mapping[Role, float]) -> float:
    """역할별 평균 보상을 비율대로 평균한다. 일찍 멈추기가 쓴다."""
    weight = sum(shares[role] for role in means)
    return sum(means[role] * shares[role] for role in means) / weight


def _grade_cause(problem: str, content: str) -> Graded:
    parsed = Problem.model_validate_json(problem)
    result = verification.score(parsed, content)
    return Graded(
        result.reward / MAX_REWARD[Role.CAUSE],
        verification.solved(parsed, result),
        asdict(result)
        | {"group": str(parsed.cause), "true_cause": str(parsed.cause), "lines": len(parsed.lines)},
    )


def _grade_mapping(problem: str, content: str) -> Graded:
    parsed = MappingProblem.model_validate_json(problem)
    result = mapping.score(parsed, content)
    return Graded(
        result.reward / MAX_REWARD[Role.MAPPING],
        result.correct,
        asdict(result) | {"group": str(parsed.kind), "has_match": parsed.match is not None},
    )


_load: dict[Role, Callable[[Path], Sequence[Problem | MappingProblem]]] = {
    Role.CAUSE: load_problems,
    Role.MAPPING: load_mapping,
}
_grade: dict[Role, Callable[[str, str], Graded]] = {
    Role.CAUSE: _grade_cause,
    Role.MAPPING: _grade_mapping,
}


class MixedReward:
    """TRL의 보상 함수. 문제의 역할로 채점하고 응답마다 기록을 남긴다.

    평가 배치는 크기가 같아, 배치마다 남긴 "역할 보상 합/배치 크기"와 "역할 수/배치 크기"의
    평균끼리 나누면 역할별 평균 보상이 된다(MixedBestAdapter가 쓴다).
    """

    __name__ = "mixed"

    def __init__(self, log: Path) -> None:
        self._log = log

    def __call__(
        self,
        completions: Sequence[Sequence[dict[str, Any]]],
        problem: Sequence[str],
        role: Sequence[str],
        completion_ids: Sequence[Sequence[int]] | None = None,
        log_metric: Callable[[str, float], None] | None = None,
        trainer_state: TrainerState | None = None,
        **_: object,
    ) -> list[float]:
        roles = [Role(name) for name in role]
        # 생각이 길어 잘리면 답이 없을 수 있다.
        contents = [str(turns[-1].get("content") or "") for turns in completions]
        graded = [grade(r, p, c) for r, p, c in zip(roles, problem, contents, strict=True)]
        lengths = [len(ids) for ids in completion_ids or [()] * len(graded)]
        step = trainer_state.global_step if trainer_state else 0
        self._log.parent.mkdir(parents=True, exist_ok=True)
        with self._log.open("a", encoding="utf-8") as file:
            for r, p, c, g, tokens in zip(roles, problem, contents, graded, lengths, strict=True):
                row = g.record | {
                    "step": step,
                    "role": r,
                    "id": json.loads(p)["id"],
                    "reward": g.reward,
                    "solved": g.solved,
                    "tokens": tokens,
                    "content": c,
                }
                file.write(json.dumps(row, ensure_ascii=False) + "\n")
        if log_metric is not None:
            size = len(graded)
            for r in Role:
                mine = [g for g, own in zip(graded, roles, strict=True) if own is r]
                log_metric(f"보상 합/{r}", sum(g.reward for g in mine) / size)
                log_metric(f"수/{r}", len(mine) / size)
            log_metric("형식 맞음", mean(bool(g.record["well_formed"]) for g in graded))
            # 짝이 있는 매핑 문제에서 "해당 없음"을 고른 비율을 평가마다 보려고 둘 다 남긴다.
            log_metric("짝 있는 매핑", sum(bool(g.record.get("has_match")) for g in graded) / size)
            log_metric("놓친 매핑", sum(bool(g.record.get("missed")) for g in graded) / size)
        return [g.reward for g in graded]


def role_means(metrics: Mapping[str, float], prefix: str = "eval_") -> dict[Role, float]:
    """MixedReward가 남긴 값으로 역할별 평균 보상을 구한다. 평가에 없던 역할은 뺀다."""
    means = {}
    for r in Role:
        count = metrics.get(f"{prefix}수/{r}", 0.0)
        if count > 0:
            means[r] = metrics[f"{prefix}보상 합/{r}"] / count
    return means
