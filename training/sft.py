"""풀이 예시 학습(거절 샘플링 미세조정). 26B가 스스로 쓴 답 가운데 코드가 정답으로 확인한 것만
따라 쓰게 한다. 다른 모델의 답은 쓰지 않는다.

    python -m training.sft training/configs/sft.yaml [덮어쓸 설정...]

예시는 training/sample.py의 결과에서 고른다. 끝까지 썼고, 받을 수 있는 점수를 모두 받았고,
원인도 맞힌 답 가운데 문제마다 짧은 것부터 몇 개만 쓴다. 짧은 답을 고르는 것은 답이 잘리는
문제를 줄이기 위해서다. 평가 회사의 문제는 쓰지 않는다.
"""

import argparse
import json
import sys
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict

from training.problem import Problem, load_problems
from training.sample import is_example, read_rows


class SftConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    model: str
    train_file: Path
    # 평가 회사가 섞이지 않았는지 확인하는 데만 쓴다.
    eval_file: Path
    answers: tuple[Path, ...]
    output_dir: Path
    per_problem: int = 2
    experts_4bit: bool = False
    gpu_memory_fraction: float | None = None
    lora: dict[str, Any]
    sft: dict[str, Any]


def load_config(*paths: Path) -> SftConfig:
    """뒤에 온 파일이 앞의 값을 덮어쓴다."""
    merged: dict[str, Any] = {}
    for path in paths:
        for key, value in yaml.safe_load(path.read_text(encoding="utf-8")).items():
            merged[key] = {**merged.get(key, {}), **value} if isinstance(value, dict) else value
    return SftConfig.model_validate(merged)


def choose(
    problems: Sequence[Problem], rows: Iterable[Mapping[str, Any]], per_problem: int
) -> list[tuple[Problem, list[int]]]:
    """문제마다 정답인 답을 짧은 것부터 고른다. 같은 답은 한 번만 쓴다."""
    by_id = {problem.id: problem for problem in problems}
    found: dict[str, dict[tuple[int, ...], None]] = defaultdict(dict)
    for row in rows:
        problem = by_id.get(row["id"])
        if problem is not None and is_example(problem, row):
            found[row["id"]][tuple(row["completion_ids"])] = None
    chosen = []
    for problem in problems:
        for completion in sorted(found[problem.id], key=len)[:per_problem]:
            chosen.append((problem, list(completion)))
    return chosen


def examples(
    chosen: Sequence[tuple[Problem, list[int]]],
    tokenizer: Any,  # noqa: ANN401
) -> list[dict[str, list[int]]]:
    """생성할 때와 같은 프롬프트 뒤에 생성한 토큰을 그대로 붙인다. 답 부분만 학습한다."""
    rows = []
    for problem, completion in chosen:
        prompt = tokenizer.apply_chat_template(
            problem.messages(), add_generation_prompt=True, enable_thinking=True, return_dict=False
        )
        rows.append(
            {
                "input_ids": [*prompt, *completion],
                "completion_mask": [0] * len(prompt) + [1] * len(completion),
            }
        )
    return rows


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, nargs="+")
    args = parser.parse_args(argv)
    config = load_config(*args.config)

    import torch
    from datasets import Dataset
    from peft import LoraConfig
    from transformers.trainer_utils import get_last_checkpoint
    from trl import SFTConfig, SFTTrainer

    from training.grpo import read_tokenizer
    from training.quantized import load_quantized

    train = load_problems(config.train_file)
    evaluation = load_problems(config.eval_file)
    if shared := {p.corp_code for p in train} & {p.corp_code for p in evaluation}:
        raise ValueError(f"학습과 평가에 같은 회사가 있다: {sorted(shared)}")
    rows = [row for path in config.answers for row in read_rows(path)]
    chosen = choose(train, rows, config.per_problem)
    if not chosen:
        raise ValueError("정답으로 확인된 답이 하나도 없다")
    tokenizer = read_tokenizer(config.model)
    data = examples(chosen, tokenizer)
    config.output_dir.mkdir(parents=True, exist_ok=True)
    picked = {"examples": len(data), "problems": len({p.id for p, _ in chosen})}
    picked["tokens"] = sum(len(row["input_ids"]) for row in data)
    (config.output_dir / "examples.json").write_text(json.dumps(picked), encoding="utf-8")
    print(f"풀이 예시 {picked['examples']}개(문제 {picked['problems']}개)")

    settings = dict(config.sft)
    model: Any = config.model
    if config.gpu_memory_fraction and torch.cuda.is_available():
        torch.cuda.set_per_process_memory_fraction(config.gpu_memory_fraction)
    if config.experts_4bit:
        options = settings.pop("model_init_kwargs")
        device = "cpu" if settings.get("use_cpu") else "cuda"
        model = load_quantized(config.model, getattr(torch, options["dtype"]), device)
    trainer = SFTTrainer(
        model=model,
        args=SFTConfig(output_dir=str(config.output_dir), completion_only_loss=True, **settings),
        train_dataset=Dataset.from_list(data),
        processing_class=tokenizer,
        peft_config=LoraConfig(task_type="CAUSAL_LM", **config.lora),
    )
    last = get_last_checkpoint(str(config.output_dir))
    trainer.train(resume_from_checkpoint=last or None)
    # 본 학습 설정을 정할 때 학습 속도(토큰/초)를 이 기록에서 읽는다.
    trainer.state.save_to_json(str(config.output_dir / "trainer_state.json"))
    trainer.save_model(str(config.output_dir / "adapter"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
