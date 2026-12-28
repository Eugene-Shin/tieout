"""GRPO 시험 학습. GPU 서버에서 vLLM 서버를 먼저 띄우고 실행한다(docs/pilot-training.md).

uv run python -m training.grpo probe training/configs/pilot.yaml   # 난이도 측정
uv run python -m training.grpo train training/configs/pilot.yaml   # 학습. 끊기면 이어서 한다
"""

import argparse
import json
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import torch
import yaml
from datasets import Dataset
from peft import LoraConfig
from pydantic import BaseModel, ConfigDict
from transformers import AutoTokenizer, PreTrainedTokenizerBase, TrainerCallback
from transformers.trainer_utils import get_last_checkpoint
from trl import GRPOConfig, GRPOTrainer
from trl.chat_template_utils import add_response_schema

from training.datasets.difficulty import ROLLOUTS
from training.problem import Problem, load_problems
from training.quantized import load_quantized
from training.rewards.verification import RewardFunction


class RunConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    model: str
    train_file: Path
    eval_file: Path
    output_dir: Path
    # 전문가 층을 4비트로 줄여 48GB 한 장에 싣는다(training/quantized.py).
    experts_4bit: bool = False
    # 윈도우에서는 GPU 메모리가 넘치면 멈추지 않고 일반 메모리로 넘어가 컴퓨터 전체가 느려진다.
    gpu_memory_fraction: float | None = None
    lora: dict[str, Any]
    grpo: dict[str, Any]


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

    def __init__(self, reward: RewardFunction, log: Path) -> None:
        self._reward = reward
        self._log = log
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
            "peak_gb": round(torch.cuda.max_memory_reserved() / 1e9, 1)
            if torch.cuda.is_available()
            else 0,
        }
        with self._log.open("a", encoding="utf-8") as file:
            file.write(json.dumps(row) + "\n")


def dataset(problems: Sequence[Problem]) -> Dataset:
    return Dataset.from_list(
        [{"prompt": p.messages(), "problem": p.model_dump_json()} for p in problems]
    )


def build_trainer(config: RunConfig, mode: str) -> GRPOTrainer:
    train = load_problems(config.train_file)
    settings = dict(config.grpo)
    if mode == "probe":
        evaluation = train
        settings["num_generations_eval"] = ROLLOUTS
        # 평가 배치는 문제당 응답 수로 나누어떨어져야 한다.
        settings["per_device_eval_batch_size"] = ROLLOUTS * 4
    else:
        evaluation = load_problems(config.eval_file)
        if shared := {p.corp_code for p in train} & {p.corp_code for p in evaluation}:
            raise ValueError(f"학습과 평가에 같은 회사가 있다: {sorted(shared)}")
    if config.gpu_memory_fraction and torch.cuda.is_available():
        torch.cuda.set_per_process_memory_fraction(config.gpu_memory_fraction)
    model: Any = config.model
    if config.experts_4bit:
        options = settings.pop("model_init_kwargs")
        device = "cpu" if settings.get("use_cpu") else "cuda"
        model = load_quantized(config.model, getattr(torch, options["dtype"]), device)
    timing = Timing(
        RewardFunction(config.output_dir / f"rollouts-{mode}.jsonl"),
        config.output_dir / "timing.jsonl",
    )
    return GRPOTrainer(
        model=model,
        reward_funcs=timing,
        callbacks=[timing],
        args=GRPOConfig(output_dir=str(config.output_dir), **settings),
        train_dataset=dataset(train),
        eval_dataset=dataset(evaluation),
        processing_class=read_tokenizer(config.model),
        peft_config=LoraConfig(task_type="CAUSAL_LM", **config.lora),
    )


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
