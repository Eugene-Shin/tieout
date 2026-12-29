import json
import random
from pathlib import Path
from types import SimpleNamespace

from tests.training.samples import broken, clean
from tests.training.test_mapping_reward import answer, problem
from tests.training.test_verification_reward import RIGHT, text
from training.mapping import save_mapping
from training.problem import save_problems
from training.roles import (
    MixedReward,
    Role,
    Task,
    grade,
    load_tasks,
    mix,
    role_means,
    weighted,
)


def tasks(role: Role, count: int) -> list[Task]:
    return [Task(role, f"{role}{n}", "00000001", [], "{}") for n in range(count)]


def test_each_role_is_loaded_with_its_own_messages(tmp_path: Path) -> None:
    save_problems(tmp_path / "cause.jsonl", [broken()])
    save_mapping(tmp_path / "mapping.jsonl", [problem("C02")])
    (cause,) = load_tasks(Role.CAUSE, tmp_path / "cause.jsonl")
    (mapped,) = load_tasks(Role.MAPPING, tmp_path / "mapping.jsonl")
    assert (cause.role, cause.id, cause.messages) == (Role.CAUSE, "P2", broken().messages())
    assert (mapped.role, mapped.messages) == (Role.MAPPING, problem("C02").messages())


def test_rewards_are_scaled_to_the_best_of_each_role() -> None:
    cause = grade(Role.CAUSE, broken().model_dump_json(), text(RIGHT))
    mapped = grade(Role.MAPPING, problem("C02").model_dump_json(), answer("C02"))
    assert (cause.reward, cause.solved) == (1.0, True)
    assert (mapped.reward, mapped.solved) == (1.0, True)
    wrong = grade(Role.MAPPING, problem("C02").model_dump_json(), answer("C01"))
    assert (wrong.reward, wrong.solved) == (-1.0, False)


def test_the_mix_follows_the_shares_and_is_limited_by_the_scarcest_role() -> None:
    mixed = mix(
        {Role.MAPPING: tasks(Role.MAPPING, 100), Role.CAUSE: tasks(Role.CAUSE, 6)},
        {Role.MAPPING: 0.85, Role.CAUSE: 0.15},
        random.Random(0),  # noqa: S311
    )
    counts = {role: sum(t.role is role for t in mixed) for role in Role}
    assert counts == {Role.MAPPING: 34, Role.CAUSE: 6}
    assert [t.role for t in mixed] != sorted(t.role for t in mixed)


def test_a_role_without_a_share_is_left_out() -> None:
    mixed = mix(
        {Role.MAPPING: tasks(Role.MAPPING, 3), Role.CAUSE: tasks(Role.CAUSE, 3)},
        {Role.MAPPING: 1.0, Role.CAUSE: 0.0},
        random.Random(0),  # noqa: S311
    )
    assert {t.role for t in mixed} == {Role.MAPPING}


def test_the_reward_function_records_and_reports_each_role(tmp_path: Path) -> None:
    metrics: dict[str, float] = {}
    reward = MixedReward(tmp_path / "rollouts.jsonl")
    rewards = reward(
        completions=[
            [{"role": "assistant", "content": text(RIGHT)}],
            [{"role": "assistant", "content": answer("C01")}],
            [{"role": "assistant"}],
            [{"role": "assistant", "content": answer("C02")}],
        ],
        problem=[
            broken().model_dump_json(),
            problem("C02").model_dump_json(),
            clean().model_dump_json(),
            problem("C02").model_dump_json(),
        ],
        role=[Role.CAUSE, Role.MAPPING, Role.CAUSE, Role.MAPPING],
        completion_ids=[[1], [2, 3], [4], [5]],
        log_metric=metrics.__setitem__,
        trainer_state=SimpleNamespace(global_step=3),
    )
    assert rewards == [1.0, -1.0, 0.0, 1.0]
    rows = [json.loads(r) for r in (tmp_path / "rollouts.jsonl").read_text().splitlines()]
    assert [(r["step"], r["role"], r["id"], r["tokens"]) for r in rows] == [
        (3, "원인 추정", "P2", 1),
        (3, "항목 매핑", "1", 2),
        (3, "원인 추정", "P1", 1),
        (3, "항목 매핑", "1", 1),
    ]
    assert metrics["형식 맞음"] == 0.75
    # 두 매핑 문제 모두 짝이 있고, 놓친 답은 없다.
    assert metrics["짝 있는 매핑"] == 0.5
    assert metrics["놓친 매핑"] == 0.0
    means = role_means(metrics, prefix="")
    assert means == {Role.CAUSE: 0.5, Role.MAPPING: 0.0}


def test_a_role_missing_from_the_evaluation_is_not_averaged() -> None:
    metrics = {"eval_보상 합/원인 추정": 0.2, "eval_수/원인 추정": 0.4, "eval_수/항목 매핑": 0.0}
    assert role_means(metrics) == {Role.CAUSE: 0.5}


def test_the_stopping_score_weights_each_role_by_its_share() -> None:
    shares = {Role.MAPPING: 0.85, Role.CAUSE: 0.15}
    assert weighted({Role.MAPPING: 1.0, Role.CAUSE: 0.0}, shares) == 0.85
    assert weighted({Role.CAUSE: 0.4}, shares) == 0.4
