"""48GB 한 장에서 생성은 vLLM으로, 학습은 transformers로 번갈아 한다.

transformers로 26B를 생성하면 한 단계에 32분이 걸린다(docs/pilot-training.md). 원본을 vLLM에 한 벌
더 싣는 것은 51.6GB라 안 들어가므로, vLLM에는 4비트로 줄인 배포본(NVFP4, 약 16GB)을 올린다.
학습 중에는 vLLM이 가중치를 CPU 메모리로 내려 두고(sleep), 생성할 때만 GPU로 올린다.

학습한 어댑터는 단계마다 저장해 vLLM에 LoRA로 붙인다. 생성 모델(NVFP4)과 학습 모델(전문가 층
nf4)은 줄인 방식이 달라 확률이 조금 다르다. TRL은 use_vllm이 꺼져 있으면 이 차이를 보정하지
않으므로, 생성 쪽 로그 확률도 함께 넘겨 기록만 남긴다.
"""

import os
import shutil
import time
from collections.abc import Callable, Sequence
from itertools import groupby
from pathlib import Path
from typing import Any

# 구글이 vLLM용 4비트를 내지 않아 vLLM을 만드는 곳(Red Hat)이 줄인 것을 쓴다.
FAST_MODEL = "RedHatAI/gemma-4-26B-A4B-it-NVFP4"

# 프롬프트마다 (응답 토큰, 토큰별 로그 확률)을 n개씩 돌려준다.
type Answers = list[list[tuple[list[int], list[float]]]]
type Generate = Callable[[list[list[int]], int, int, Any], Answers]


class VllmRollout:
    """TRL GRPOTrainer의 rollout_func. 같은 프롬프트가 응답 수만큼 이어서 들어온다."""

    def __init__(
        self,
        tokenizer: Any,  # noqa: ANN401
        folder: Path,
        max_tokens: int,
        generate: Generate,
        sleep: Callable[[], None],
        wake: Callable[[], None],
    ) -> None:
        self._tokenizer = tokenizer
        self._folder = folder
        self._max_tokens = max_tokens
        self._generate = generate
        self._sleep = sleep
        self._wake = wake
        self._adapter: Any = None
        self._adapter_step = -1
        self.seconds = 0.0

    def __call__(self, prompts: Sequence[list[dict[str, str]]], trainer: Any) -> dict[str, Any]:  # noqa: ANN401
        step = trainer.state.global_step
        if step != self._adapter_step:
            self._adapter = self._save_adapter(trainer.model, step)
            self._adapter_step = step
        asked = [self._prompt(prompt) for prompt in prompts]
        # 같은 프롬프트를 한 번만 보내고 응답 수만큼 받는다.
        groups = [(ids, len(list(same))) for ids, same in groupby(asked)]
        counts = {count for _, count in groups}
        if len(counts) != 1:
            raise ValueError(f"프롬프트마다 응답 수가 달라 한 번에 만들 수 없다: {sorted(counts)}")
        begin = time.perf_counter()
        self._empty_torch_cache()
        self._wake()
        try:
            answers = self._generate(
                [list(ids) for ids, _ in groups], counts.pop(), self._max_tokens, self._adapter
            )
        finally:
            self._sleep()
        self.seconds = time.perf_counter() - begin
        result: dict[str, Any] = {"prompt_ids": [], "completion_ids": [], "logprobs": []}
        for (ids, _), outputs in zip(groups, answers, strict=True):
            for completion, logprobs in outputs:
                result["prompt_ids"].append(list(ids))
                result["completion_ids"].append(completion)
                result["logprobs"].append(logprobs)
        return result

    def _prompt(self, messages: list[dict[str, str]]) -> tuple[int, ...]:
        ids = self._tokenizer.apply_chat_template(
            messages, add_generation_prompt=True, enable_thinking=True, return_dict=False
        )
        return tuple(ids)

    def _save_adapter(self, model: Any, step: int) -> Any:  # noqa: ANN401
        """학습 전(0단계)에도 저장한다. 시작 어댑터가 있으면 그것이 붙어야 하기 때문이다."""
        folder = self._folder / f"step-{step}"
        model.save_pretrained(str(folder))
        # 지난 단계의 어댑터는 vLLM이 이미 다 썼다. 단계마다 쌓이면 수백 단계에 수십 GB가 된다.
        if self._adapter_step >= 0:
            shutil.rmtree(self._folder / f"step-{self._adapter_step}", ignore_errors=True)
        return adapter_request(folder, step)

    @staticmethod
    def _empty_torch_cache() -> None:
        # torch가 잡아 둔 빈 메모리를 돌려줘야 vLLM이 다시 올라온다.
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()


def adapter_request(folder: Path, step: int) -> Any:  # noqa: ANN401
    from vllm.lora.request import LoRARequest

    # 이름과 번호가 같으면 vLLM이 예전 어댑터를 다시 쓴다. 단계마다 새 번호를 준다.
    return LoRARequest(f"step-{step}", step + 1, str(folder.resolve()))


def start_vllm(
    max_model_len: int, memory: float, stop_ids: Sequence[int], *, lora: bool = True
) -> tuple[Generate, Callable[[], None], Callable[[], None]]:
    """학습 모델보다 먼저 올린다. vLLM은 시작할 때 비어 있는 GPU 메모리로 KV 캐시 크기를 정한다."""
    from trl.trainer.utils import ensure_master_addr_port
    from vllm import LLM, SamplingParams

    # 엔진을 별도 프로세스로 띄우지 않고 이 프로세스에서 돌린다(TRL colocate와 같은 방식).
    for name, value in (("RANK", "0"), ("LOCAL_RANK", "0"), ("WORLD_SIZE", "1")):
        os.environ.setdefault(name, value)
    ensure_master_addr_port()
    llm = LLM(
        model=FAST_MODEL,
        max_model_len=max_model_len,
        gpu_memory_utilization=memory,
        max_num_seqs=64,
        max_num_batched_tokens=4096,
        limit_mm_per_prompt={"image": 0, "audio": 0, "video": 0},
        enable_lora=lora,
        max_lora_rank=16,
        max_loras=1,
        enable_sleep_mode=True,
        distributed_executor_backend="external_launcher",
        logprobs_mode="processed_logprobs",
        # 켜 두면 잠든 동안에도 torch가 쓸 수 있는 메모리를 묶어 둔다(TRL과 같은 이유).
        enable_extensible_kv_cache=False,
        seed=0,
    )

    def generate(prompts: list[list[int]], n: int, max_tokens: int, adapter: Any) -> Answers:  # noqa: ANN401
        return [
            [
                (list(o.token_ids), [next(iter(lp.values())).logprob for lp in o.logprobs or []])
                for o in output.outputs
            ]
            for output in llm.generate(
                [{"prompt_token_ids": ids} for ids in prompts],
                SamplingParams(
                    n=n,
                    temperature=1.0,
                    max_tokens=max_tokens,
                    stop_token_ids=list(stop_ids),
                    logprobs=0,
                ),
                lora_request=adapter,
                use_tqdm=False,
            )
        ]

    llm.sleep(level=1)
    return generate, lambda: llm.sleep(level=1), llm.wake_up
