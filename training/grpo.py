"""GRPO 시험 학습. GPU 서버에서 vLLM 서버를 먼저 띄우고 실행한다(docs/pilot-training.md).

uv run python -m training.grpo probe training/configs/pilot.yaml   # 난이도 측정
uv run python -m training.grpo train training/configs/pilot.yaml   # 학습. 끊기면 이어서 한다
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import yaml
from datasets import Dataset
from peft import LoraConfig
from pydantic import BaseModel, ConfigDict
from transformers import AutoTokenizer, PreTrainedTokenizerBase
from transformers.trainer_utils import get_last_checkpoint
from trl import GRPOConfig, GRPOTrainer
from trl.chat_template_utils import add_response_schema

from training.datasets.difficulty import ROLLOUTS
from training.problem import Problem, load_problems
from training.rewards.verification import RewardFunction


class RunConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    model: str
    train_file: Path
    eval_file: Path
    output_dir: Path
    lora: dict[str, Any]
    grpo: dict[str, Any]


def load_config(path: Path) -> RunConfig:
    return RunConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def read_tokenizer(model: str) -> PreTrainedTokenizerBase:
    tokenizer = AutoTokenizer.from_pretrained(model)
    # TRL은 도구를 쓸 때만 응답 형식을 등록한다. 등록하지 않으면 생각과 답이 한 문자열로 붙어
    # 모든 응답이 형식 위반이 된다.
    if getattr(tokenizer, "response_template", None) is None:
        tokenizer = add_response_schema(tokenizer)
    return tokenizer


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
    return GRPOTrainer(
        model=config.model,
        reward_funcs=RewardFunction(config.output_dir / f"rollouts-{mode}.jsonl"),
        args=GRPOConfig(output_dir=str(config.output_dir), **settings),
        train_dataset=dataset(train),
        eval_dataset=dataset(evaluation),
        processing_class=read_tokenizer(config.model),
        peft_config=LoraConfig(task_type="CAUSAL_LM", **config.lora),
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("probe", "train"))
    parser.add_argument("config", type=Path)
    args = parser.parse_args(argv)
    config = load_config(args.config)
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
