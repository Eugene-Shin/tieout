"""풀이 예시 학습(거절 샘플링 미세조정). 26B가 스스로 쓴 답 가운데 코드가 정답으로 확인한 것만
따라 쓰게 한다. 다른 모델의 답은 쓰지 않는다.

    python -m training.sft training/configs/sft.yaml [덮어쓸 설정...]

예시는 training/sample.py의 결과에서 고른다. 끝까지 썼고 지금의 채점 코드로 다시 채점해
받을 수 있는 점수를 모두 받은 답 가운데 문제마다 짧은 것부터 몇 개만 쓴다. 짧은 답을 고르는
것은 답이 잘리는 문제를 줄이기 위해서다. 평가 회사의 문제는 쓰지 않는다.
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

from training.mapping import Kind, MappingProblem
from training.roles import Role, Task, grade, load_tasks
from training.sample import read_rows


class RoleFiles(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    train: Path
    eval: Path
    # 이 역할의 문제를 푼 결과(training/sample.py).
    answers: tuple[Path, ...]


class SftConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    model: str
    # 원인 추정만 학습할 때의 파일. roles가 있으면 쓰지 않는다.
    train_file: Path | None = None
    # 평가 회사가 섞이지 않았는지 확인하는 데만 쓴다.
    eval_file: Path | None = None
    answers: tuple[Path, ...] = ()
    # 여러 역할의 풀이 예시를 함께 학습할 때 역할마다 파일.
    roles: dict[Role, RoleFiles] | None = None
    output_dir: Path
    per_problem: int = 2
    # 매핑에서 "해당 없음" 예시를 종류별 "해당 없음" 문제 비율까지만 남긴다(balance).
    balance_none: bool = False
    experts_4bit: bool = False
    gpu_memory_fraction: float | None = None
    lora: dict[str, Any]
    sft: dict[str, Any]

    def role_files(self) -> dict[Role, RoleFiles]:
        if self.roles:
            return self.roles
        if self.train_file is None or self.eval_file is None:
            raise ValueError("train_file과 eval_file, 또는 roles가 필요하다")
        return {
            Role.CAUSE: RoleFiles(train=self.train_file, eval=self.eval_file, answers=self.answers)
        }


def load_config(*paths: Path) -> SftConfig:
    """뒤에 온 파일이 앞의 값을 덮어쓴다."""
    merged: dict[str, Any] = {}
    for path in paths:
        for key, value in yaml.safe_load(path.read_text(encoding="utf-8")).items():
            merged[key] = {**merged.get(key, {}), **value} if isinstance(value, dict) else value
    return SftConfig.model_validate(merged)


def choose(
    tasks: Sequence[Task], rows: Iterable[Mapping[str, Any]], per_problem: int
) -> list[tuple[Task, list[int]]]:
    """문제마다 정답인 답을 짧은 것부터 고른다. 같은 답은 한 번만 쓴다.

    점수표가 바뀌었을 수 있어 기록된 점수 대신 답을 지금의 채점 코드로 다시 채점한다.
    """
    by_id = {task.id: task for task in tasks}
    found: dict[str, dict[tuple[int, ...], None]] = defaultdict(dict)
    for row in rows:
        task = by_id.get(row["id"])
        if task is None or not row["finished"]:
            continue
        if grade(task.role, task.problem, row["content"]).solved:
            found[row["id"]][tuple(row["completion_ids"])] = None
    chosen = []
    for task in tasks:
        for completion in sorted(found[task.id], key=len)[:per_problem]:
            chosen.append((task, list(completion)))
    return chosen


def balance(
    chosen: Sequence[tuple[Task, list[int]]], tasks: Sequence[Task]
) -> list[tuple[Task, list[int]]]:
    """매핑 예시에서 "해당 없음"이 정답인 것을 종류별 문제 비율까지만 남긴다. 짧은 것부터 둔다.

    맞힌 답만 모으면 짝을 찾기 어려운 문제에서 "해당 없음"이 더 자주 맞아, 예시가 문제보다
    "해당 없음" 쪽으로 치우친다. 그대로 배우면 짝이 있는 줄을 놓치는 버릇이 굳을 수 있다.
    """
    truth: dict[str, tuple[Kind, bool]] = {}
    for task in tasks:
        if task.role is Role.MAPPING:
            problem = MappingProblem.model_validate_json(task.problem)
            truth[task.id] = (problem.kind, problem.match is None)
    keep: set[int] = set()
    for kind in Kind:
        flags = [none for k, none in truth.values() if k is kind]
        share = sum(flags) / len(flags) if flags else 0.0
        mine = [i for i, (task, _) in enumerate(chosen) if truth.get(task.id, (None,))[0] is kind]
        nones = sorted(
            (i for i in mine if truth[chosen[i][0].id][1]), key=lambda i: len(chosen[i][1])
        )
        matched = len(mine) - len(nones)
        allowed = len(nones) if share >= 1 else round(matched * share / (1 - share))
        keep.update(nones[:allowed])
    return [
        pair
        for i, pair in enumerate(chosen)
        if pair[0].id not in truth or not truth[pair[0].id][1] or i in keep
    ]


def examples(
    chosen: Sequence[tuple[Task, list[int]]],
    tokenizer: Any,  # noqa: ANN401
) -> list[dict[str, list[int]]]:
    """생성할 때와 같은 프롬프트 뒤에 생성한 토큰을 그대로 붙인다. 답 부분만 학습한다."""
    rows = []
    for task, completion in chosen:
        prompt = tokenizer.apply_chat_template(
            task.messages, add_generation_prompt=True, enable_thinking=True, return_dict=False
        )
        rows.append(
            {
                "input_ids": [*prompt, *completion],
                "completion_mask": [0] * len(prompt) + [1] * len(completion),
            }
        )
    return rows


def fit(
    data: Sequence[dict[str, list[int]]], max_length: int | None
) -> tuple[list[dict[str, list[int]]], int]:
    """max_length보다 긴 예시를 뺀다. TRL은 끝을 잘라 최종 답이 빠진 생각만 배우게 한다."""
    if max_length is None:
        return list(data), 0
    kept = [row for row in data if len(row["input_ids"]) <= max_length]
    return kept, len(data) - len(kept)


def keep_checkpoints(folder: Path, picked: Mapping[str, Any]) -> bool:
    """체크포인트를 만든 예시 묶음과 지금 묶음이 같은지 본다. 다르면 체크포인트를 stale-로 비킨다.

    이어 하기는 같은 묶음을 같은 순서로 섞는다고 보고 앞 단계만큼 건너뛴다. 묶음이 바뀌면 순서가
    달라져 본 예시를 또 보거나 못 본 예시를 건너뛴다.
    """
    try:
        old = json.loads((folder / "examples.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return True
    keys = ("examples", "problems", "tokens")
    if all(old.get(key) == picked.get(key) for key in keys):
        return True
    for path in folder.glob("checkpoint-*"):
        path.rename(path.with_name(f"stale-{path.name}"))
    return False


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, nargs="+")
    args = parser.parse_args(argv)
    config = load_config(*args.config)

    import torch
    from datasets import Dataset
    from peft import LoraConfig
    from trl import SFTConfig, SFTTrainer

    from training.durable import last_checkpoint
    from training.grpo import YieldGpu, read_tokenizer, yielded
    from training.quantized import load_quantized

    files = config.role_files()
    chosen = []
    for role, paths in files.items():
        train = load_tasks(role, paths.train)
        evaluation = load_tasks(role, paths.eval)
        if shared := {t.corp_code for t in train} & {t.corp_code for t in evaluation}:
            raise ValueError(f"학습과 평가에 같은 회사가 있다: {sorted(shared)}")
        rows = [row for path in paths.answers for row in read_rows(path)]
        found = choose(train, rows, config.per_problem)
        chosen += balance(found, train) if config.balance_none else found
    if not chosen:
        raise ValueError("정답으로 확인된 답이 하나도 없다")
    tokenizer = read_tokenizer(config.model)
    data, dropped = fit(examples(chosen, tokenizer), config.sft.get("max_length"))
    if not data:
        raise ValueError("길이 한도 안에 드는 풀이 예시가 없다")
    config.output_dir.mkdir(parents=True, exist_ok=True)
    picked: dict[str, Any] = {"examples": len(data), "problems": len({t.id for t, _ in chosen})}
    picked["too_long"] = dropped
    picked["by_role"] = {str(role): sum(t.role is role for t, _ in chosen) for role in files}
    picked["tokens"] = sum(len(row["input_ids"]) for row in data)
    if not keep_checkpoints(config.output_dir, picked):
        print("풀이 예시 묶음이 체크포인트 때와 달라 처음부터 합니다(옛 것은 stale-).", flush=True)
    (config.output_dir / "examples.json").write_text(json.dumps(picked), encoding="utf-8")
    print(
        f"풀이 예시 {picked['examples']}개(문제 {picked['problems']}개, 길어서 뺀 예시 {dropped}개)"
    )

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
        callbacks=[YieldGpu()],
    )
    trainer.train(resume_from_checkpoint=last_checkpoint(config.output_dir))
    if code := yielded(trainer):
        return code
    # 본 학습 설정을 정할 때 학습 속도(토큰/초)를 이 기록에서 읽는다.
    trainer.state.save_to_json(str(config.output_dir / "trainer_state.json"))
    trainer.save_model(str(config.output_dir / "adapter"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
