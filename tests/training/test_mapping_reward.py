import json
from pathlib import Path

import pytest

from training.mapping import Kind, MappingProblem
from training.rewards.mapping import MappingRewardFunction, score
from worker.harness.mapping import Question, places
from worker.parsing.model import Scope


def problem(match: str | None) -> MappingProblem:
    labels = ["매출채권", "재고자산", "기타자산"]
    question = Question(
        scope=Scope.SEPARATE,
        source="보고서 본문의 재무상태표",
        target="감사보고서의 재무상태표",
        item=places(["유동재고자산"])[0],
        candidates=places(labels),
    )
    return MappingProblem(
        id="1",
        corp_code="00000001",
        rcept_no="1",
        kind=Kind.AUDITED,
        question=question,
        match=match,
    )


def answer(match: str | None) -> str:
    return json.dumps({"match": match, "explanation": "."})


@pytest.mark.parametrize(
    ("truth", "content", "reward"),
    [
        ("C02", answer("C02"), 1),
        (None, answer(None), 1),
        # 짝을 놓치면 "검증 불가"로 남을 뿐이라 틀린 짝보다 낫다.
        ("C02", answer(None), 0),
        ("C02", answer("C01"), -1),
        (None, answer("C01"), -1),
        ("C02", answer("C09"), -1),
        ("C02", "C02", -1),
    ],
)
def test_a_wrong_pair_costs_more_than_a_missed_one(
    truth: str | None, content: str, reward: int
) -> None:
    assert score(problem(truth), content).reward == reward


def test_the_reward_function_records_every_answer(tmp_path: Path) -> None:
    log = tmp_path / "log.jsonl"
    metrics: dict[str, float] = {}
    problems = [problem("C02"), problem(None)]
    rewards = MappingRewardFunction(log)(
        [[{"content": answer("C02")}], [{"content": None}]],
        [p.model_dump_json() for p in problems],
        log_metric=metrics.__setitem__,
    )
    assert rewards == [1.0, -1.0]
    assert metrics["짝 맞음"] == 0.5
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [(row["kind"], row["correct"]) for row in rows] == [
        ("감사보고서", True),
        ("감사보고서", False),
    ]
