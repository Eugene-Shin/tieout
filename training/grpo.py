"""GRPO 시험 학습. GPU 서버에서 vLLM 서버를 먼저 띄우고 실행한다(docs/pilot-training.md).

uv run python -m training.grpo probe training/configs/pilot.yaml   # 난이도 측정
uv run python -m training.grpo train training/configs/pilot.yaml   # 학습. 끊기면 이어서 한다
"""

import argparse
import json
import random
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

import torch
import yaml
from datasets import Dataset
from peft import LoraConfig, PeftModel
from pydantic import BaseModel, ConfigDict
from transformers import (
    AutoModelForImageTextToText,
    AutoTokenizer,
    PreTrainedTokenizerBase,
    TrainerCallback,
)
from transformers.trainer_utils import get_last_checkpoint
from trl import GRPOConfig, GRPOTrainer
from trl.chat_template_utils import add_response_schema

from training.datasets.difficulty import ROLLOUTS
from training.quantized import load_quantized
from training.roles import MixedReward, Role, Task, load_tasks, mix, role_means, weighted
from training.rollout import VllmRollout, start_vllm


class RoleFiles(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    train: Path
    eval: Path
    # 학습 문제에서 이 역할이 차지하는 비율.
    share: float


class RunConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    model: str
    # 원인 추정만 학습할 때의 파일. roles가 있으면 쓰지 않는다.
    train_file: Path | None = None
    eval_file: Path | None = None
    # 여러 역할을 섞어 학습할 때 역할마다 파일과 비율(training/roles.py).
    roles: dict[Role, RoleFiles] | None = None
    output_dir: Path
    # 전문가 층을 4비트로 줄여 48GB 한 장에 싣는다(training/quantized.py).
    experts_4bit: bool = False
    # 윈도우에서는 GPU 메모리가 넘치면 멈추지 않고 일반 메모리로 넘어가 컴퓨터 전체가 느려진다.
    gpu_memory_fraction: float | None = None
    # trainer: 학습하는 모델로 직접 생성한다. vllm: 4비트 배포본을 같은 GPU에 올려 번갈아 쓴다
    # (training/rollout.py). vllm_memory는 vLLM이 깨어 있을 때 쓰는 GPU 비율이다.
    generator: Literal["trainer", "vllm"] = "trainer"
    vllm_memory: float = 0.45
    # 풀이 예시로 먼저 학습한 어댑터(training/sft.py). 여기서부터 이어 학습한다.
    init_adapter: Path | None = None
    # 평가 평균 보상이 이만큼 넘게 오르지 않은 평가가 patience번 이어지면 멈춘다. 0이면 끝까지 돈다.
    patience: int = 0
    min_delta: float = 0.03
    lora: dict[str, Any]
    grpo: dict[str, Any]

    def role_files(self) -> dict[Role, RoleFiles]:
        if self.roles:
            return self.roles
        if self.train_file is None or self.eval_file is None:
            raise ValueError("train_file과 eval_file, 또는 roles가 필요하다")
        return {Role.CAUSE: RoleFiles(train=self.train_file, eval=self.eval_file, share=1.0)}


def load_config(*paths: Path) -> RunConfig:
    """뒤에 온 파일이 앞의 값을 덮어쓴다."""
    merged: dict[str, Any] = {}
    for path in paths:
        for key, value in yaml.safe_load(path.read_text(encoding="utf-8")).items():
            merged[key] = {**merged.get(key, {}), **value} if isinstance(value, dict) else value
    return RunConfig.model_validate(merged)


def read_tokenizer(model: str) -> PreTrainedTokenizerBase:
    tokenizer = AutoTokenizer.from_pretrained(model)
    # TRL은 도구를 쓸 때만 응답 형식을 등록한다. 등록하지 않으면 생각과 답이 한 문자열로 붙어
    # 모든 응답이 형식 위반이 된다.
    if getattr(tokenizer, "response_template", None) is None:
        tokenizer = add_response_schema(tokenizer)
    return tokenizer


class Timing(TrainerCallback):  # type: ignore[misc]
    """단계마다 생성과 학습에 걸린 시간, 생성한 토큰 수, GPU 메모리 최댓값을 남긴다."""

    def __init__(self, reward: MixedReward, log: Path, rollout: VllmRollout | None = None) -> None:
        self._reward = reward
        self._log = log
        self._rollout = rollout
        self.__name__ = reward.__name__

    def __call__(self, *args: Any, **kwargs: Any) -> list[float]:  # noqa: ANN401
        # 채점은 생성이 끝난 직후에 한 번 불린다.
        self._generated = time.perf_counter()
        self._tokens = sum(len(ids) for ids in kwargs["completion_ids"])
        return self._reward(*args, **kwargs)

    def on_step_begin(self, *_: object, **__: object) -> None:
        self._begin = time.perf_counter()
        if torch.cuda.is_available():
            torch.cuda.reset_peak_memory_stats()

    def on_step_end(self, _args: object, state: Any, *_: object, **__: object) -> None:  # noqa: ANN401
        row = {
            "step": state.global_step,
            "generate_seconds": round(self._generated - self._begin, 3),
            "update_seconds": round(time.perf_counter() - self._generated, 3),
            "tokens": self._tokens,
            # 생성 시간 중 vLLM을 올리고 내린 시간(training/rollout.py).
            "wake_seconds": round(self._rollout.wake_seconds, 3) if self._rollout else 0,
            "sleep_seconds": round(self._rollout.sleep_seconds, 3) if self._rollout else 0,
            "free_gb": round(self._rollout.free_gb, 1) if self._rollout else 0,
            "free_gb_before": round(self._rollout.free_gb_before, 1) if self._rollout else 0,
            "peak_gb": round(torch.cuda.max_memory_reserved() / 1e9, 1)
            if torch.cuda.is_available()
            else 0,
        }
        with self._log.open("a", encoding="utf-8") as file:
            file.write(json.dumps(row) + "\n")


class BestAdapter(TrainerCallback):  # type: ignore[misc]
    """평가 점수가 가장 높은 어댑터를 따로 저장하고, 더 오르지 않으면 학습을 멈춘다.

    멈췄다 이어 해도 기록이 남도록 상태를 파일에 둔다.
    """

    def __init__(
        self,
        folder: Path,
        patience: int,
        min_delta: float,
        shares: dict[Role, float] | None = None,
    ) -> None:
        self._folder = folder
        self._record = folder / "best.json"
        self._patience = patience
        self._min_delta = min_delta
        self._shares = shares

    def _state(self) -> dict[str, Any]:
        if self._record.is_file():
            state: dict[str, Any] = json.loads(self._record.read_text(encoding="utf-8"))
            return state
        return {"best": None, "step": None, "stale": 0, "history": [], "warnings": []}

    def on_evaluate(
        self,
        _args: object,
        state: Any,  # noqa: ANN401
        control: Any,  # noqa: ANN401
        metrics: dict[str, float],
        model: Any = None,  # noqa: ANN401
        **_: object,
    ) -> None:
        means = role_means(metrics)
        reward = weighted(means, self._shares) if self._shares and means else None
        reward = metrics.get("eval_reward") if reward is None else reward
        if reward is None:
            return
        saved = self._state()
        entry = {"step": state.global_step, "reward": reward}
        if means:
            entry["roles"] = {str(role): value for role, value in means.items()}
            saved.setdefault("warnings", []).extend(_dropped(saved["history"], means))
        saved["history"].append(entry)
        if saved["best"] is None or reward > saved["best"] + self._min_delta:
            saved |= {"best": reward, "step": state.global_step, "stale": 0}
            if model is not None:
                model.save_pretrained(str(self._folder / "best-adapter"))
        else:
            saved["stale"] += 1
        self._folder.mkdir(parents=True, exist_ok=True)
        self._record.write_text(json.dumps(saved, indent=1), encoding="utf-8")
        if self._patience and saved["stale"] >= self._patience:
            control.should_training_stop = True


# 한 역할의 평가 보상이 그 역할의 최고점보다 이만큼 넘게 떨어지면 경고를 남긴다.
ROLE_DROP = 0.05


def _dropped(history: Sequence[dict[str, Any]], means: dict[Role, float]) -> list[str]:
    """비율대로 평균한 점수는 오르는데 한 역할만 떨어지는 것을 잡는다."""
    warnings = []
    for role, value in means.items():
        past = [entry["roles"][role] for entry in history if role in entry.get("roles", {})]
        if past and value < max(past) - ROLE_DROP:
            warnings.append(f"{role} 평가 보상 {value:.3f}, 최고 {max(past):.3f}에서 떨어짐")
    return warnings


def dataset(tasks: Sequence[Task]) -> Dataset:
    return Dataset.from_list(
        [{"prompt": t.messages, "problem": t.problem, "role": str(t.role)} for t in tasks]
    )


def build_trainer(config: RunConfig, mode: str) -> GRPOTrainer:
    files = config.role_files()
    shares = {role: files[role].share for role in files}
    by_role = {role: load_tasks(role, files[role].train) for role in files}
    train = mix(by_role, shares, random.Random(0))  # noqa: S311
    settings = dict(config.grpo)
    if mode == "probe":
        evaluation = train
        settings["num_generations_eval"] = ROLLOUTS
        # 평가 배치는 문제당 응답 수로 나누어떨어져야 한다.
        settings["per_device_eval_batch_size"] = ROLLOUTS * 4
    else:
        evaluation = [t for role in files for t in load_tasks(role, files[role].eval)]
        if shared := {t.corp_code for t in train} & {t.corp_code for t in evaluation}:
            raise ValueError(f"학습과 평가에 같은 회사가 있다: {sorted(shared)}")
    tokenizer = read_tokenizer(config.model)
    rollout = None
    begin = time.perf_counter()
    loaded: dict[str, float] = {}
    if config.generator == "vllm":
        # vLLM이 먼저 GPU 메모리를 재고 잠든 뒤에 학습 모델을 올린다.
        generate, sleep, wake = start_vllm(
            settings["max_completion_length"] + PROMPT_ROOM,
            config.vllm_memory,
            stop_ids(tokenizer),
        )
        maximum = settings["max_completion_length"]
        adapters = config.output_dir / "rollout-adapters"
        rollout = VllmRollout(tokenizer, adapters, maximum, generate, sleep, wake)
        loaded["vllm_start_seconds"] = round(time.perf_counter() - begin, 1)
        begin = time.perf_counter()
    if config.gpu_memory_fraction and torch.cuda.is_available():
        torch.cuda.set_per_process_memory_fraction(config.gpu_memory_fraction)
    model: Any = config.model
    if config.experts_4bit or config.init_adapter:
        options = settings.pop("model_init_kwargs")
        dtype = getattr(torch, options["dtype"])
        device = "cpu" if settings.get("use_cpu") else "cuda"
        model = (
            load_quantized(config.model, dtype, device)
            if config.experts_4bit
            else AutoModelForImageTextToText.from_pretrained(config.model, **options)
        )
    loaded["model_load_seconds"] = round(time.perf_counter() - begin, 1)
    config.output_dir.mkdir(parents=True, exist_ok=True)
    (config.output_dir / "load.json").write_text(json.dumps(loaded), encoding="utf-8")
    peft: LoraConfig | None = LoraConfig(task_type="CAUSAL_LM", **config.lora)
    if config.init_adapter:
        model = PeftModel.from_pretrained(model, str(config.init_adapter), is_trainable=True)
        peft = None
    timing = Timing(
        MixedReward(config.output_dir / f"rollouts-{mode}.jsonl"),
        config.output_dir / "timing.jsonl",
        rollout,
    )
    best = BestAdapter(config.output_dir, config.patience, config.min_delta, shares)
    return GRPOTrainer(
        model=model,
        reward_funcs=timing,
        callbacks=[timing, best],
        args=GRPOConfig(output_dir=str(config.output_dir), **settings),
        train_dataset=dataset(train),
        eval_dataset=dataset(evaluation),
        processing_class=tokenizer,
        peft_config=peft,
        rollout_func=rollout,
    )


# 가장 긴 프롬프트(세부 항목 30개 표)도 들어가는 여유.
PROMPT_ROOM = 4096


def stop_ids(tokenizer: PreTrainedTokenizerBase) -> list[int]:
    """Gemma 4는 말차례가 끝나면 <turn|>을 낸다."""
    return [tokenizer.eos_token_id, tokenizer.convert_tokens_to_ids("<turn|>")]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("probe", "train"))
    parser.add_argument("config", type=Path, nargs="+")
    args = parser.parse_args(argv)
    config = load_config(*args.config)
    trainer = build_trainer(config, args.mode)
    if args.mode == "probe":
        metrics = trainer.evaluate()
        trainer.save_metrics("probe", metrics)
    else:
        last = config.output_dir.is_dir() and get_last_checkpoint(str(config.output_dir))
        trainer.train(resume_from_checkpoint=last or None)
        trainer.save_model(str(config.output_dir / "adapter"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
