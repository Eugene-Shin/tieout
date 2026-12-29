"""서비스 질문에 답만 받기. vLLM은 가짜 생성기로 바꾼다."""

import json
from importlib.util import find_spec
from pathlib import Path
from typing import Any

import pytest

from training.ask import reply_row

QUESTION = {
    "rcept": "20260318001173",
    "key": "k1",
    "messages": [
        {"role": "system", "content": "JSON 하나만 답한다."},
        {"role": "user", "content": "후보에서 고른다."},
    ],
}


def test_a_reply_has_the_shape_the_service_reads() -> None:
    row = reply_row(QUESTION, '{"match": null}', 30, 12, False, "학습 후")
    assert row == {
        "rcept": "20260318001173",
        "key": "k1",
        "reply": {
            "content": '{"match": null}',
            "finished": False,
            "model": "학습 후",
            "usage": {"prompt_tokens": 30, "completion_tokens": 12},
            "seconds": 0.0,
        },
    }
    from worker.harness.model import Reply

    assert set(row["reply"]) == set(Reply.__slots__)


@pytest.mark.skipif(find_spec("trl") is None, reason="학습 도구가 없다")
def test_each_question_gets_one_answer_and_a_rerun_skips_them(
    tiny: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from training import ask, rollout, sample
    from training.grpo import read_tokenizer

    tokenizer = read_tokenizer(str(tiny))
    reply = tokenizer.encode('<|channel>thought\n짧게<channel|>{"match": "C01"}<turn|>')
    calls: list[tuple[int, int]] = []

    def start(*_: object, **__: object) -> Any:  # noqa: ANN401
        def generate(prompts: list[list[int]], n: int, *_: object) -> Any:  # noqa: ANN401
            calls.append((len(prompts), n))
            return [[(reply, [])] * n for _ in prompts]

        return generate, lambda: None, lambda: None

    monkeypatch.setattr(rollout, "start_vllm", start)
    monkeypatch.setattr(sample, "MODEL", str(tiny))
    questions = tmp_path / "q.jsonl"
    second = QUESTION | {"key": "k2"}
    questions.write_text(
        "".join(json.dumps(q, ensure_ascii=False) + "\n" for q in (QUESTION, second)),
        encoding="utf-8",
    )
    out = tmp_path / "out"
    assert ask.main([str(questions), str(out)]) == 0
    assert ask.main([str(questions), str(out)]) == 0
    assert calls == [(2, 1)]
    rows = [json.loads(line) for line in (out / "answers.jsonl").read_text().splitlines()]
    assert [(row["key"], row["reply"]["content"], row["reply"]["finished"]) for row in rows] == [
        ("k1", '{"match": "C01"}', True),
        ("k2", '{"match": "C01"}', True),
    ]
    assert rows[0]["reply"]["model"] == "4비트 학습 전"
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert (summary["answers"], summary["finished"]) == (2, 2)
