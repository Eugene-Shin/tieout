"""vLLM과 학습을 번갈아 하는 생성기. vLLM은 GPU가 있어야 해서 가짜 생성기로 바꿔 확인한다."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("trl")

from safetensors.torch import load_file

from tests.training.test_grpo import config_file, rollouts
from training import grpo, rollout
from training.grpo import main, read_tokenizer
from training.rollout import Answers, VllmRollout

ADAPTER_REQUEST = rollout.adapter_request
PROMPT_A = [{"role": "user", "content": "가"}]
PROMPT_B = [{"role": "user", "content": "나"}]


class FakeTokenizer:
    def apply_chat_template(self, messages: list[dict[str, str]], **_: object) -> list[int]:
        return [ord(character) for character in messages[0]["content"]]


class Recorder:
    def __init__(self, fail: bool = False) -> None:
        self.events: list[str] = []
        self.calls: list[tuple[list[list[int]], int, Any]] = []
        self.fail = fail

    def generate(self, prompts: list[list[int]], n: int, _: int, adapter: Any) -> Answers:  # noqa: ANN401
        self.events.append("generate")
        self.calls.append((prompts, n, adapter))
        if self.fail:
            raise RuntimeError("생성 실패")
        return [[([index, k], [-0.5, -0.1]) for k in range(n)] for index in range(len(prompts))]

    def sleep(self) -> None:
        self.events.append("sleep")

    def wake(self) -> None:
        self.events.append("wake")


class FakeModel:
    def save_pretrained(self, folder: str) -> None:
        Path(folder).mkdir(parents=True)


def trainer(step: int) -> Any:  # noqa: ANN401
    return SimpleNamespace(state=SimpleNamespace(global_step=step), model=FakeModel())


@pytest.fixture(autouse=True)
def no_vllm(monkeypatch: pytest.MonkeyPatch) -> None:
    """vLLM이 없는 곳에서는 LoRARequest 대신 저장한 폴더를 넘긴다."""
    monkeypatch.setattr(rollout, "adapter_request", lambda folder, step: (folder, step))


def generator(recorder: Recorder, folder: Path) -> VllmRollout:
    return VllmRollout(
        FakeTokenizer(), folder, 64, recorder.generate, recorder.sleep, recorder.wake
    )


def test_each_prompt_is_sent_once_and_answered_per_copy(tmp_path: Path) -> None:
    recorder = Recorder()
    result = generator(recorder, tmp_path)([PROMPT_A] * 3 + [PROMPT_B] * 3, trainer(0))
    ((prompts, n, _),) = recorder.calls
    assert prompts == [[ord("가")], [ord("나")]]
    assert n == 3
    assert result["prompt_ids"] == [[ord("가")]] * 3 + [[ord("나")]] * 3
    assert result["completion_ids"] == [[0, 0], [0, 1], [0, 2], [1, 0], [1, 1], [1, 2]]
    assert result["logprobs"] == [[-0.5, -0.1]] * 6
    assert recorder.events == ["wake", "generate", "sleep"]


def test_a_new_adapter_is_sent_after_each_step(tmp_path: Path) -> None:
    recorder = Recorder()
    generate = generator(recorder, tmp_path)
    for step in (0, 0, 1):
        generate([PROMPT_A] * 2, trainer(step))
    adapters = [call[2] for call in recorder.calls]
    assert adapters == [(tmp_path / "step-0", 0)] * 2 + [(tmp_path / "step-1", 1)]
    # 다 쓴 어댑터는 지운다.
    assert [folder.name for folder in tmp_path.iterdir()] == ["step-1"]


def test_each_step_gets_its_own_lora_number(tmp_path: Path) -> None:
    pytest.importorskip("vllm")
    first, second = (ADAPTER_REQUEST(tmp_path, step) for step in (0, 1))
    assert first.lora_int_id != second.lora_int_id


def test_vllm_sleeps_again_when_generation_fails(tmp_path: Path) -> None:
    recorder = Recorder(fail=True)
    with pytest.raises(RuntimeError):
        generator(recorder, tmp_path)([PROMPT_A] * 2, trainer(0))
    assert recorder.events == ["wake", "generate", "sleep"]


def test_prompts_with_different_answer_counts_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="응답 수"):
        generator(Recorder(), tmp_path)([PROMPT_A] * 2 + [PROMPT_B], trainer(0))


def fake_vllm(model: Path, monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """vLLM 대신 정해진 답을 낸다. 어댑터 경로만 기록한다."""
    tokenizer = read_tokenizer(str(model))
    reply = tokenizer.encode("<|channel>thought\n짧게<channel|>{}<turn|>", add_special_tokens=False)
    adapters: list[Any] = []

    def start(*_: object) -> Any:  # noqa: ANN401
        def generate(prompts: list[list[int]], n: int, _: int, adapter: Any) -> Answers:  # noqa: ANN401
            adapters.append(adapter)
            return [[(reply, [-1.0] * len(reply)) for _ in range(n)] for _ in prompts]

        return generate, lambda: None, lambda: None

    monkeypatch.setattr(grpo, "start_vllm", start)
    return adapters


def test_grpo_trains_on_answers_from_the_generator(
    tiny: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapters = fake_vllm(tiny, monkeypatch)
    # 48GB 설정처럼 4비트 전문가 층, 활성값 다시 계산하기와 함께 돌린다.
    path = config_file(
        tmp_path, tiny, eval_strategy="no", eval_on_start=False, gradient_checkpointing=True
    )
    extra = "generator: vllm\nexperts_4bit: true\n"
    path.write_text(path.read_text(encoding="utf-8") + extra, encoding="utf-8")
    assert main(["train", str(path)]) == 0
    assert [row["step"] for row in rollouts(tmp_path, "train")] == [0, 0, 1, 1]
    assert all(row["content"] == "{}" for row in rollouts(tmp_path, "train"))
    assert [step for _, step in adapters] == [0, 1]
    # 생성 전후 vLLM을 올리고 내린 시간과 처음 올린 시간을 남긴다.
    rows = [json.loads(line) for line in (tmp_path / "run/timing.jsonl").read_text().splitlines()]
    assert all(row["wake_seconds"] >= 0 and row["sleep_seconds"] >= 0 for row in rows)
    loaded = json.loads((tmp_path / "run/load.json").read_text())
    assert set(loaded) == {"vllm_start_seconds", "model_load_seconds"}
    # 가짜 생성기는 모든 토큰에 -1.0을 준다. 학습 모델의 확률과 차이를 단계마다 남긴다.
    metrics = [
        json.loads(line) for line in (tmp_path / "run/metrics.jsonl").read_text().splitlines()
    ]
    differences = [
        m["sampling/logp_difference/mean"] for m in metrics if "sampling/logp_difference/mean" in m
    ]
    assert len(differences) == 2
    assert all(d > 0 for d in differences)


def test_the_sampling_difference_is_corrected_and_long_answers_lose_points(
    tiny: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """본 학습 설정: 토큰마다 확률 비로 손실을 보정하고(상한 3), 상한 직전 답의 점수를 깎는다."""
    fake_vllm(tiny, monkeypatch)
    path = config_file(
        tmp_path,
        tiny,
        eval_strategy="no",
        eval_on_start=False,
        vllm_importance_sampling_mode="token_truncate",
        vllm_importance_sampling_clip_max=3.0,
        mask_truncated_completions=False,
    )
    extra = "generator: vllm\nimportance_correction: true\nsoft_overlong_cache: 4\n"
    path.write_text(path.read_text(encoding="utf-8") + extra, encoding="utf-8")
    assert main(["train", str(path)]) == 0
    metrics = [
        json.loads(line) for line in (tmp_path / "run/metrics.jsonl").read_text().splitlines()
    ]
    steps = [m for m in metrics if "sampling/importance_sampling_ratio/mean" in m]
    assert len(steps) == 2
    assert all(0 <= m["sampling/frac_modified_importance_sampling_ratio"] <= 1 for m in steps)
    # 가짜 답 "{}"와 끝 토큰은 상한(8) 안이라 깎이지 않는다.
    assert all(m["rewards/soft_overlong_punishment_reward/mean"] <= 0 for m in steps)


def test_training_continues_from_a_given_adapter(
    tiny: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = tmp_path / "first"
    path = config_file(first, tiny, max_steps=1, eval_strategy="no", eval_on_start=False)
    assert main(["train", str(path)]) == 0
    start = first / "run" / "adapter"

    adapters = fake_vllm(tiny, monkeypatch)
    second = tmp_path / "second"
    path = config_file(second, tiny, max_steps=1, eval_strategy="no", eval_on_start=False)
    extra = f"generator: vllm\ninit_adapter: {start}\n"
    path.write_text(path.read_text(encoding="utf-8") + extra, encoding="utf-8")
    assert main(["train", str(path)]) == 0
    # 첫 생성에 붙는 어댑터가 넘겨받은 어댑터와 같다.
    given = load_file(start / "adapter_model.safetensors")
    used = load_file(adapters[0][0] / "adapter_model.safetensors")
    assert given.keys() == used.keys()
    assert all(given[name].equal(used[name]) for name in given)


def test_training_from_a_given_adapter_resumes_after_a_stop(
    tiny: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """본 학습은 하루 가까이 돈다. 멈췄다 다시 실행하면 마지막 저장 단계부터 잇는다."""
    first = tmp_path / "first"
    path = config_file(first, tiny, max_steps=1, eval_strategy="no", eval_on_start=False)
    assert main(["train", str(path)]) == 0

    adapters = fake_vllm(tiny, monkeypatch)
    second = tmp_path / "second"
    path = config_file(second, tiny, max_steps=1, eval_strategy="no", eval_on_start=False)
    extra = f"generator: vllm\ninit_adapter: {first / 'run' / 'adapter'}\n"
    path.write_text(path.read_text(encoding="utf-8") + extra, encoding="utf-8")
    assert main(["train", str(path)]) == 0
    text = path.read_text(encoding="utf-8").replace("max_steps: 1", "max_steps: 2")
    path.write_text(text, encoding="utf-8")
    assert main(["train", str(path)]) == 0
    assert [row["step"] for row in rollouts(second, "train")] == [0, 0, 1, 1]
    # 이어 할 때 처음 붙는 어댑터는 시작 어댑터가 아니라 1단계까지 학습한 것이다.
    resumed = load_file(adapters[-1][0] / "adapter_model.safetensors")
    saved = load_file(second / "run" / "checkpoint-1" / "adapter_model.safetensors")
    assert all(resumed[name].equal(saved[name]) for name in saved)


def test_periodic_evaluation_also_uses_the_generator(
    tiny: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 본 학습은 40단계마다 평가한다. 시험 GRPO는 평가를 끄므로 여기서 미리 본다.
    adapters = fake_vllm(tiny, monkeypatch)
    path = config_file(tmp_path, tiny, eval_strategy="steps", eval_steps=1, eval_on_start=False)
    extra = "generator: vllm\npatience: 5\n"
    path.write_text(path.read_text(encoding="utf-8") + extra, encoding="utf-8")
    assert main(["train", str(path)]) == 0
    text = (tmp_path / "run" / "rollouts-train.jsonl").read_text(encoding="utf-8")
    evaluated = [row for row in map(json.loads, text.splitlines()) if row["id"].startswith("E")]
    assert evaluated
    assert all(row["content"] == "{}" for row in evaluated)
    best = json.loads((tmp_path / "run" / "best.json").read_text(encoding="utf-8"))
    assert [row["step"] for row in best["history"]] == [1, 2]
    assert len(adapters) > 2


def test_grpo_yields_the_gpu_after_saving_and_resumes_from_there(
    tiny: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """다른 작업에 양보하면 그 단계를 저장하고 끝난다. 다시 실행하면 저장한 곳부터 잇는다."""
    from training.courtesy import YIELD_CODE

    adapters = fake_vllm(tiny, monkeypatch)
    pause = tmp_path / "PAUSE"
    pause.touch()
    monkeypatch.setenv("TIEOUT_PAUSE_FILE", str(pause))
    path = config_file(tmp_path, tiny, eval_strategy="no", eval_on_start=False)
    path.write_text(path.read_text(encoding="utf-8") + "generator: vllm\n", encoding="utf-8")
    assert main(["train", str(path)]) == YIELD_CODE
    assert (tmp_path / "run/checkpoint-1").is_dir()
    assert not (tmp_path / "run/adapter").exists()

    pause.unlink()
    assert main(["train", str(path)]) == 0
    assert (tmp_path / "run/adapter").is_dir()
    assert [step for _, step in adapters] == [0, 1]
