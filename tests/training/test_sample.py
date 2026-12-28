"""답 만들기와 채점, 요약. vLLM은 가짜 생성기로 바꾼다."""

import json
from importlib.util import find_spec
from pathlib import Path
from typing import Any

import pytest

from tests.training.samples import broken, clean
from training.problem import save_problems
from training.sample import is_example, record, summarize

ANSWER = {
    "has_error": True,
    "row": "R03",
    "cause": "전기 수치 복사",
    "recalculated": "1166000000",
    "evidence": ["R03"],
    "explanation": "재고 당기 값이 전기와 같다.",
}


def answer(**changes: object) -> str:
    return json.dumps(ANSWER | changes, ensure_ascii=False)


def test_a_full_score_with_the_right_cause_is_an_example() -> None:
    row = record(broken(), 0, answer(), [1, 2, 3], finished=True)
    assert row["reward"] == 2
    assert is_example(broken(), row)


@pytest.mark.parametrize(
    ("content", "finished"),
    [(answer(), False), (answer(cause="단위 착오"), True), (answer(row="R02"), True)],
)
def test_a_cut_or_partly_wrong_answer_is_not_an_example(content: str, finished: bool) -> None:
    assert not is_example(broken(), record(broken(), 0, content, [1, 2], finished))


def test_a_normal_table_has_the_same_best_score() -> None:
    content = answer(has_error=False, row=None, cause="오류 없음", recalculated="1204000000")
    row = record(clean(), 0, content, [1], finished=True)
    assert row["reward"] == 2
    assert is_example(clean(), row)


def test_the_summary_counts_cuts_by_length_and_solved_answers() -> None:
    rows = [
        record(broken(), 0, answer(), [0] * 5000, finished=True),
        record(broken(), 1, "", [0] * 16384, finished=False),
    ]
    summary = summarize([broken()], rows)
    assert summary["answers"] == 2
    assert summary["solved"] == 0.5
    assert summary["cut_at"]["4096"] == 1.0
    assert summary["cut_at"]["8192"] == 0.5
    assert summary["solved_count"] == {"1": 1}
    assert summary["examples"] == 1


needs_trl = pytest.mark.skipif(find_spec("trl") is None, reason="학습 도구가 없다")


@needs_trl
def test_answers_are_saved_and_a_rerun_skips_them(
    tiny: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from training import rollout, sample
    from training.grpo import read_tokenizer

    tokenizer = read_tokenizer(str(tiny))
    reply = tokenizer.encode(f"<|channel>thought\n짧게<channel|>{answer()}<turn|>")
    calls: list[int] = []

    def start(*_: object, **__: object) -> Any:  # noqa: ANN401
        def generate(prompts: list[list[int]], n: int, *_: object) -> Any:  # noqa: ANN401
            calls.append(len(prompts))
            return [[(reply, [])] * n for _ in prompts]

        return generate, lambda: None, lambda: None

    monkeypatch.setattr(rollout, "start_vllm", start)
    monkeypatch.setattr(sample, "MODEL", str(tiny))
    save_problems(tmp_path / "p.jsonl", [broken(), clean()])
    out = tmp_path / "out"
    assert sample.main([str(tmp_path / "p.jsonl"), str(out), "--answers", "2"]) == 0
    assert sample.main([str(tmp_path / "p.jsonl"), str(out), "--answers", "2"]) == 0
    assert calls == [2]
    rows = [json.loads(line) for line in (out / "answers.jsonl").read_text().splitlines()]
    assert [(row["id"], row["finished"]) for row in rows] == [("P2", True)] * 2 + [("P1", True)] * 2
    assert [row["solved"] for row in rows] == [True, True, False, False]
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["examples"] == 2
