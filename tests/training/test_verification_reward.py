import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tests.training.samples import broken, clean
from training.problem import Cause
from training.rewards.verification import MAX_REWARD, RewardFunction, score

RIGHT = {
    "has_error": True,
    "row": "R03",
    "cause": "전기 수치 복사",
    "recalculated": "1,166,000,000",
    "evidence": ["R01", "R03"],
    "explanation": "당기 값이 전기 값과 같다.",
}
NORMAL = RIGHT | {
    "has_error": False,
    "row": None,
    "cause": "오류 없음",
    "recalculated": "1204000000",
}


def text(answer: dict[str, Any], **changes: object) -> str:
    return json.dumps(answer | changes, ensure_ascii=False)


@pytest.mark.parametrize(
    ("changes", "reward"),
    [
        ({}, 2),
        # 다른 행을 짚었고 그 행에는 전기 수치 복사가 성립하지 않는다.
        ({"row": "R02"}, -1),
        ({"recalculated": "1,204,000,000"}, 1),
        # 행은 맞았지만 원인이 틀렸고 그 행에 성립하지도 않는다.
        ({"cause": "부호 오류"}, 0),
        ({"evidence": ["R09"]}, 1),
        ({"row": "R09"}, -1),
        ({"has_error": False, "row": None, "cause": "오류 없음"}, 0),
        ({"row": None, "cause": "목록에 없음"}, 0),
    ],
)
def test_reward_on_a_broken_table(changes: dict[str, Any], reward: int) -> None:
    assert score(broken(), text(RIGHT, **changes)).reward == reward


def test_the_cause_counts_only_on_the_right_row() -> None:
    right = score(broken(), text(RIGHT))
    assert (right.located, right.cause, right.reward) == (True, True, MAX_REWARD)
    elsewhere = score(broken(), text(RIGHT, row="R02"))
    assert elsewhere.cause
    assert elsewhere.reward < 0


def test_unlisted_is_the_full_answer_when_no_listed_cause_fits() -> None:
    unlisted = broken().model_copy(update={"cause": Cause.UNLISTED, "row": None})
    assert score(unlisted, text(RIGHT, row=None, cause="목록에 없음")).reward == MAX_REWARD
    assert score(unlisted, text(RIGHT)).reward == 0


def test_a_false_alarm_costs_two_points() -> None:
    assert score(clean(), text(NORMAL)).reward == MAX_REWARD
    alarm = score(clean(), text(NORMAL, has_error=True, row="R02", cause="부호 오류"))
    assert alarm.false_alarm
    assert alarm.reward == -2


@pytest.mark.parametrize(
    "content",
    [
        "",
        "오류가 있습니다.",
        f"답: {text(RIGHT)}",
        text(RIGHT, has_error="true"),
        text(RIGHT, row=None),
        text(RIGHT, cause="오류 없음"),
        text(NORMAL, row="R03"),
        text(RIGHT, recalculated="약 11억"),
        text(RIGHT, recalculated="NaN"),
        text({k: v for k, v in RIGHT.items() if k != "evidence"}),
    ],
)
def test_a_malformed_answer_scores_zero(content: str) -> None:
    result = score(broken(), content)
    assert not result.well_formed
    assert result.reward == 0


@pytest.mark.parametrize("explanation", [None, 3, ["근거"]])
def test_the_explanation_does_not_change_the_score(explanation: object) -> None:
    assert score(broken(), text(RIGHT, explanation=explanation)).reward == MAX_REWARD


def test_a_fenced_answer_is_accepted() -> None:
    assert score(broken(), f"```json\n{text(RIGHT)}\n```").reward == MAX_REWARD


def test_a_number_may_be_written_as_a_json_number() -> None:
    assert score(broken(), text(RIGHT, recalculated=1166000000)).reward == MAX_REWARD


def test_the_trl_reward_function_scores_logs_and_records(tmp_path: Path) -> None:
    metrics: dict[str, float] = {}
    path = tmp_path / "rollouts.jsonl"
    reward = RewardFunction(path)
    rewards = reward(
        completions=[
            [{"role": "assistant", "reasoning_content": "생각", "content": text(RIGHT)}],
            [{"role": "assistant", "content": "잘린 답"}],
        ],
        problem=[broken().model_dump_json(), clean().model_dump_json()],
        completion_ids=[[1, 2, 3], [4]],
        log_metric=metrics.__setitem__,
        trainer_state=SimpleNamespace(global_step=7),
    )
    assert rewards == [2.0, 0.0]
    assert metrics["형식 맞음"] == 0.5
    rows = [json.loads(row) for row in path.read_text(encoding="utf-8").splitlines()]
    assert [(r["step"], r["id"], r["reward"], r["solved"], r["tokens"]) for r in rows] == [
        (7, "P2", 2, True, 3),
        (7, "P1", 0, False, 1),
    ]


def test_a_completion_without_content_is_malformed(tmp_path: Path) -> None:
    reward = RewardFunction(tmp_path / "rollouts.jsonl")
    turn = [{"role": "assistant", "reasoning_content": "끝나지 않은 생각"}]
    assert reward(completions=[turn], problem=[broken().model_dump_json()]) == [0.0]


def test_either_swapped_row_is_the_right_place() -> None:
    swapped = broken().model_copy(update={"cause": Cause.LABEL, "row": "R03", "partner": "R04"})
    for row, located in (("R03", True), ("R04", True), ("R02", False)):
        answer = {
            "has_error": True,
            "row": row,
            "cause": "항목 이름을 잘못 붙임",
            "recalculated": "0",
            "evidence": [],
        }
        assert score(swapped, json.dumps(answer, ensure_ascii=False)).located is located


def test_several_candidates_is_the_full_answer_when_the_table_cannot_tell() -> None:
    ambiguous = broken().model_copy(update={"cause": Cause.AMBIGUOUS, "row": None})
    assert score(ambiguous, text(RIGHT, row=None, cause="후보 여럿")).reward == MAX_REWARD
    # 후보 중 하나를 골라도 점수는 없지만 감점도 없다.
    assert score(ambiguous, text(RIGHT)).reward == 0
