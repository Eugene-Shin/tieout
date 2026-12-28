"""생성 측정이 답 길이와 채점 결과를 빠짐없이 남기는지 가짜 생성기로 본다."""

import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from tests.training.samples import broken, clean

pytest.importorskip("trl")

from training.grpo import read_tokenizer
from training.speed import measure, spread


def test_every_answer_is_scored_with_its_length(tiny: Path, tmp_path: Path) -> None:
    tokenizer = read_tokenizer(str(tiny))
    problem = broken()
    answer = {
        "has_error": True,
        "row": problem.row,
        "recalculated": str(problem.recalculation().computed),
        "cause": problem.cause.value,
        "evidence": [problem.row],
        "explanation": "",
    }
    good = tokenizer.encode(
        f"<|channel>thought\n생각<channel|>{json.dumps(answer, ensure_ascii=False)}<turn|>",
        add_special_tokens=False,
    )
    cut = tokenizer.encode("<|channel>thought\n생각", add_special_tokens=False)
    seen: list[str] = []

    def generate(prompts: Sequence[Sequence[int]]) -> list[list[list[int]]]:
        seen.extend(tokenizer.decode(p) for p in prompts)
        return [[good, cut] for _ in prompts]

    result = measure([problem, clean()], tokenizer, generate, tmp_path / "rollouts.jsonl")
    lines = (tmp_path / "rollouts.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in lines]
    assert [row["id"] for row in rows] == ["P2", "P2", "P1", "P1"]
    assert [row["solved"] for row in rows] == [True, False, False, False]
    assert [row["tokens"] for row in rows] == [len(good), len(cut)] * 2
    assert result["tokens"] == 2 * (len(good) + len(cut))
    assert result["solved"] == 1
    # 학습할 때와 같은 프롬프트(생각 켜기)를 써야 길이를 비교할 수 있다.
    assert all("<|think|>" in text for text in seen)


def test_the_sample_mixes_error_and_normal_problems() -> None:
    # 파일에는 회사마다 정상 1개, 오류 3개가 같은 순서로 들어 있다.
    chosen = spread(list(range(160)), 40)
    assert len(set(chosen)) == 40
    assert {i % 4 for i in chosen} == {0, 1, 2, 3}
