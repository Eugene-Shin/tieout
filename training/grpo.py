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
from trl import GRPOConfig, GRPOTrainer
from trl.chat_template_utils import add_response_schema
from trl.rewards import get_soft_overlong_punishment

from training.courtesy import DEADLINE_CODE, YIELD_CODE, Courtesy, Pace, too_late
from training.datasets.difficulty import ROLLOUTS
from training.durable import last_checkpoint, recover_folder, replace_folder, write_atomic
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
    # vLLM이 받아들일 최대 길이. 비우면 답 길이 상한 + 프롬프트 여유. GPU 점검은 짧은 답으로
    # 돌면서도 본 학습의 가장 긴 길이로 KV 캐시가 충분한지 보려고 따로 준다.
    vllm_max_model_len: int | None = None
    # 풀이 예시로 먼저 학습한 어댑터(training/sft.py). 여기서부터 이어 학습한다.
    init_adapter: Path | None = None
    # 평가 평균 보상이 이만큼 넘게 오르지 않은 평가가 patience번 이어지면 멈춘다. 0이면 끝까지 돈다.
    patience: int = 0
    min_delta: float = 0.03
    # 짝이 있는 매핑 문제에서 "해당 없음"을 고른 비율이 첫 평가보다 이만큼 넘게 오른 평가는
    # 최고점으로 고르지 않는다. None이면 경고만 남긴다.
    missed_rise_limit: float | None = None
    # 0이 아니면 답 길이 상한 앞 이만큼의 구간에서 길수록 점수를 깎는다(DAPO 식 13).
    soft_overlong_cache: int = 0
    # 생성 모델과 학습 모델의 확률 비로 손실을 보정한다(grpo의 vllm_importance_sampling_* 값).
    importance_correction: bool = False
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


# 마감 전에 멈출 때 저장과 마무리에 남기는 시간(초).
DEADLINE_MARGIN = 1800.0


class YieldGpu(TrainerCallback):  # type: ignore[misc]
    """단계가 끝날 때마다 묻고, 양보하거나 마감이 가까우면 그 단계를 저장한 뒤 학습을 멈춘다."""

    def __init__(self, courtesy: Courtesy | None = None, pace: Pace | None = None) -> None:
        self._courtesy = courtesy or Courtesy()
        self._pace = pace
        self.reason: str | None = None
        self.late = False

    def on_train_begin(self, *_: object, **__: object) -> None:
        self._courtesy.calibrate()
        self._pace = self._pace or Pace()

    def on_step_end(self, _args: object, _state: object, control: object, **__: object) -> None:
        longest = self._pace.tick() if self._pace else 0.0
        reason = self._courtesy.reason()
        if late := too_late(longest + DEADLINE_MARGIN):
            reason, self.late = late, True
        if reason:
            print(f"GPU 양보: {reason}. 이 단계까지 저장하고 멈춥니다.", flush=True)
            self.reason = reason
            control.should_save = True  # type: ignore[attr-defined]
            control.should_training_stop = True  # type: ignore[attr-defined]


class Trainer(GRPOTrainer):  # type: ignore[misc]
    """생성 모델(vLLM NVFP4)과 학습 모델(전문가 층 nf4)이 같은 답 토큰에 주는 로그 확률 차이.

    TRL은 use_vllm이 꺼진 rollout_func 경로에서 이 차이를 재지 않는다. 기본은 기록만 하고
    (training/rollout.py), correct_importance가 켜지면 TRL의 vLLM 확률 비 보정을 그대로 쓴다.
    크면 생성과 학습의 정책이 달라 GRPO 신호가 흐려진다.
    """

    _last_logps: torch.Tensor | None = None
    correct_importance = False

    def _get_per_token_logps_and_entropies(self, *args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
        result = super()._get_per_token_logps_and_entropies(*args, **kwargs)
        self._last_logps = result[0]
        return result

    def _compute_loss(self, model: Any, inputs: dict[str, Any]) -> Any:  # noqa: ANN401
        sampling = inputs.get("sampling_per_token_logps")
        # TRL은 보정을 use_vllm일 때만 한다. 손실을 구하는 동안만 켠다.
        before: bool = self.use_vllm  # type: ignore[has-type]
        self.use_vllm = before or (self.correct_importance and sampling is not None)
        try:
            loss = super()._compute_loss(model, inputs)
        finally:
            self.use_vllm = before
        if sampling is not None and self._last_logps is not None:
            delta = (self._last_logps.detach() - sampling).abs()
            delta = delta[inputs["completion_mask"].bool() & ~torch.isnan(delta)]
            if delta.numel():
                mode = "train" if self.model.training else "eval"
                self._metrics[mode]["sampling/logp_difference/mean"].append(delta.mean().item())
                self._metrics[mode]["sampling/logp_difference/max"].append(delta.max().item())
        return loss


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

    def on_log(
        self,
        _args: object,
        _state: object,
        _control: object,
        logs: dict[str, float] | None = None,
        **__: object,
    ) -> None:
        # 보상, 형식, 확률 차이 같은 단계별 지표. trainer_state.json은 저장 폴더 안에만 있다.
        with (self._log.parent / "metrics.jsonl").open("a", encoding="utf-8") as file:
            file.write(json.dumps(logs or {}, ensure_ascii=False) + "\n")

    def on_step_end(self, _args: object, state: Any, *_: object, **__: object) -> None:  # noqa: ANN401
        row = {
            "step": state.global_step,
            "generate_seconds": round(self._generated - self._begin, 3),
            "update_seconds": round(time.perf_counter() - self._generated, 3),
            "tokens": self._tokens,
            # 생성 시간 중 vLLM을 올리고 내린 시간(training/rollout.py).
            "wake_seconds": round(self._rollout.wake_seconds, 3) if self._rollout else 0,
            "sleep_seconds": round(self._rollout.sleep_seconds, 3) if self._rollout else 0,
            "offload_seconds": round(self._rollout.offload_seconds, 3) if self._rollout else 0,
            "restore_seconds": round(self._rollout.restore_seconds, 3) if self._rollout else 0,
            "free_gb": round(self._rollout.free_gb, 1) if self._rollout else 0,
            "free_gb_before": round(self._rollout.free_gb_before, 1) if self._rollout else 0,
            # 프로세스 방식에서 vLLM이 잡은 메모리와 KV 캐시(training/rollout.py memory_report).
            "vllm": self._rollout.report if self._rollout else {},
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
        missed_rise_limit: float | None = None,
    ) -> None:
        self._missed_rise_limit = missed_rise_limit
        self._folder = folder
        self._record = folder / "best.json"
        # 최고점 어댑터를 바꾸는 도중에 꺼졌으면 다 쓴 쪽으로 되돌린다.
        recover_folder(folder / "best-adapter")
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
        missed = missed_share(metrics)
        excluded = False
        if missed is not None:
            entry["missed"] = missed
            first = saved.setdefault("first_missed", missed)
            if missed - first > MISSED_WARNING:
                saved.setdefault("warnings", []).append(
                    f'{state.global_step}단계: 짝 있는 매핑에서 "해당 없음" {missed:.1%}, '
                    f"처음 {first:.1%}"
                )
            limit = self._missed_rise_limit
            excluded = limit is not None and missed - first > limit
            entry["excluded"] = excluded
        saved["history"].append(entry)
        if not excluded and (saved["best"] is None or reward > saved["best"] + self._min_delta):
            saved |= {"best": reward, "step": state.global_step, "stale": 0}
            if model is not None:
                replace_folder(
                    self._folder / "best-adapter", lambda path: model.save_pretrained(str(path))
                )
        else:
            saved["stale"] += 1
        self._folder.mkdir(parents=True, exist_ok=True)
        write_atomic(self._record, json.dumps(saved, indent=1))
        if self._patience and saved["stale"] >= self._patience:
            control.should_training_stop = True


# 한 역할의 평가 보상이 그 역할의 최고점보다 이만큼 넘게 떨어지면 경고를 남긴다.
ROLE_DROP = 0.05
# 짝 있는 매핑에서 "해당 없음" 비율이 첫 평가보다 이만큼 넘게 오르면 경고를 남긴다.
MISSED_WARNING = 0.06


def missed_share(metrics: dict[str, float], prefix: str = "eval_") -> float | None:
    """MixedReward가 남긴 값으로 짝 있는 매핑 문제의 "해당 없음" 비율을 구한다."""
    matched = metrics.get(f"{prefix}짝 있는 매핑", 0.0)
    if matched <= 0:
        return None
    return round(metrics.get(f"{prefix}놓친 매핑", 0.0) / matched, 4)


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
            config.vllm_max_model_len or settings["max_completion_length"] + PROMPT_ROOM,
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
    best = BestAdapter(
        config.output_dir, config.patience, config.min_delta, shares, config.missed_rise_limit
    )
    rewards: list[Any] = [timing]
    if config.soft_overlong_cache:
        rewards.append(
            get_soft_overlong_punishment(
                settings["max_completion_length"], config.soft_overlong_cache
            )
        )
    trainer = Trainer(
        model=model,
        reward_funcs=rewards,
        callbacks=[timing, best, YieldGpu()],
        args=GRPOConfig(output_dir=str(config.output_dir), **settings),
        train_dataset=dataset(train),
        eval_dataset=dataset(evaluation),
        processing_class=tokenizer,
        peft_config=peft,
        rollout_func=rollout,
    )
    trainer.correct_importance = config.importance_correction
    return trainer


def yielded(trainer: Any) -> int:  # noqa: ANN401
    """양보나 마감으로 멈췄으면 그 끝 코드, 아니면 0. 끝난 것이 아니라 어댑터를 저장하지 않는다."""
    for callback in trainer.callback_handler.callbacks:
        if isinstance(callback, YieldGpu) and callback.reason:
            return DEADLINE_CODE if callback.late else YIELD_CODE
    return 0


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
        trainer.train(resume_from_checkpoint=last_checkpoint(config.output_dir))
        if code := yielded(trainer):
            return code
        trainer.save_model(str(config.output_dir / "adapter"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
