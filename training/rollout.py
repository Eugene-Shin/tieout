"""48GB 한 장에서 생성은 vLLM으로, 학습은 transformers로 번갈아 한다.

transformers로 26B를 생성하면 한 단계에 32분이 걸린다(docs/pilot-training.md). 원본을 vLLM에 한 벌
더 싣는 것은 51.6GB라 안 들어가므로, vLLM에는 4비트로 줄인 배포본(NVFP4, 약 16GB)을 올린다.
학습 중에는 vLLM이 가중치를 CPU 메모리로 내려 두고(sleep), 생성할 때만 GPU로 올린다. 재우기
기능이 안 되는 곳에서는 생성할 때마다 vLLM을 별도 프로세스로 띄웠다 끝낸다(VllmProcess).

학습한 어댑터는 단계마다 저장해 vLLM에 LoRA로 붙인다. 생성 모델(NVFP4)과 학습 모델(전문가 층
nf4)은 줄인 방식이 달라 확률이 조금 다르다. TRL은 use_vllm이 꺼져 있으면 이 차이를 보정하지
않으므로, 생성 쪽 로그 확률도 함께 넘겨 기록만 남긴다.
"""

import atexit
import contextlib
import multiprocessing
import os
import shutil
import time
import traceback
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import groupby
from multiprocessing.connection import Connection
from multiprocessing.process import BaseProcess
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
        # 생성 전후 vLLM을 올리고 내리는 시간. 프로세스 방식에서는 모델을 다시 올리는 시간이다.
        self.wake_seconds = 0.0
        self.sleep_seconds = 0.0
        # vLLM을 내린 뒤 GPU에 남은 빈 메모리. 학습이 쓸 자리가 돌아왔는지 본다.
        self.free_gb = 0.0
        # vLLM을 올리기 직전 빈 메모리. 학습 모델과 vLLM이 함께 들어가는지 본다.
        self.free_gb_before = 0.0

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
        self.free_gb_before = self._free_gb()
        self._wake()
        self.wake_seconds = time.perf_counter() - begin
        try:
            answers = self._generate(
                [list(ids) for ids, _ in groups], counts.pop(), self._max_tokens, self._adapter
            )
        finally:
            stop = time.perf_counter()
            self._sleep()
            self.sleep_seconds = time.perf_counter() - stop
            self.free_gb = self._free_gb()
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
    def _free_gb() -> float:
        import torch

        return torch.cuda.mem_get_info()[0] / 1e9 if torch.cuda.is_available() else 0.0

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
    """(생성, 재우기, 깨우기). 학습 모델보다 먼저 부른다.

    TIEOUT_VLLM=process면 깨울 때 vLLM을 별도 프로세스로 띄우고 재울 때 끝낸다(VllmProcess).
    아니면 이 프로세스에 올려 두고 재우기 기능으로 GPU를 비운다. vLLM은 시작할 때 비어 있는
    GPU 메모리로 KV 캐시 크기를 정하므로 학습 모델보다 먼저 올린다.
    """
    options = Options(max_model_len, memory, list(stop_ids), lora)
    if os.environ.get(MODE) == "process":
        process = VllmProcess(options)
        return process.generate, process.sleep, process.wake
    from trl.trainer.utils import ensure_master_addr_port

    # 엔진을 별도 프로세스로 띄우지 않고 이 프로세스에서 돌린다(TRL colocate와 같은 방식).
    for name, value in (("RANK", "0"), ("LOCAL_RANK", "0"), ("WORLD_SIZE", "1")):
        os.environ.setdefault(name, value)
    ensure_master_addr_port()
    llm = engine(options, sleep_mode=True)
    llm.sleep(level=1)
    return generator(llm, options.stop_ids), lambda: llm.sleep(level=1), llm.wake_up


# 재우기 방식(sleep)과 프로세스 방식(process) 중 run.sh의 GPU 점검이 고른 것.
MODE = "TIEOUT_VLLM"
# 끝내라고 한 뒤 이만큼 기다려도 남아 있으면 강제로 끝낸다.
STOP_SECONDS = 120
# vLLM을 올리는 데(모델 읽기, 컴파일, CUDA 그래프) 이보다 오래 걸리면 멈춘 것으로 본다.
WAKE_SECONDS = 900
# 프로세스 방식은 단계마다 CUDA 그래프를 새로 만든다. 한 번에 받는 답 수(max_num_seqs 64)까지
# 2의 거듭제곱만 만든다. 그 사이 크기는 다음 큰 그래프에 채워 넣어 결과는 같다.
CAPTURE_SIZES = [1, 2, 4, 8, 16, 32, 64]


@dataclass(frozen=True)
class Options:
    max_model_len: int
    memory: float
    stop_ids: list[int]
    lora: bool


def engine(options: Options, *, sleep_mode: bool) -> Any:  # noqa: ANN401
    from vllm import LLM

    # 재우기 기능은 메모리를 CUDA 가상 메모리 함수(cuMemCreate 등)로 잡는다. WSL2(드라이버
    # 597.21)에서는 이 할당이 실패해 vLLM이 뜨지 않았다(12-29 시험 학습). 프로세스 방식은 끈다.
    extra: dict[str, Any] = (
        {"enable_sleep_mode": True, "distributed_executor_backend": "external_launcher"}
        if sleep_mode
        else {"compilation_config": {"cudagraph_capture_sizes": CAPTURE_SIZES}}
    )
    return LLM(
        model=FAST_MODEL,
        max_model_len=options.max_model_len,
        gpu_memory_utilization=options.memory,
        max_num_seqs=64,
        max_num_batched_tokens=4096,
        limit_mm_per_prompt={"image": 0, "audio": 0, "video": 0},
        enable_lora=options.lora,
        max_lora_rank=16,
        max_loras=1,
        logprobs_mode="processed_logprobs",
        # 켜 두면 잠든 동안에도 torch가 쓸 수 있는 메모리를 묶어 둔다(TRL과 같은 이유).
        enable_extensible_kv_cache=False,
        seed=0,
        **extra,
    )


def generator(llm: Any, stop_ids: Sequence[int]) -> Generate:  # noqa: ANN401
    from vllm import SamplingParams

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

    return generate


def serve(connection: Connection, options: Options) -> None:
    """별도 프로세스에서 돈다. 요청을 받아 답을 돌려주고, None이나 연결 끊김이면 끝난다."""
    # 학습 프로세스의 분산 설정을 물려받으면 같은 포트를 잡으려 한다. vLLM이 스스로 정하게 둔다.
    for name in ("RANK", "LOCAL_RANK", "WORLD_SIZE", "MASTER_ADDR", "MASTER_PORT"):
        os.environ.pop(name, None)
    # 엔진을 손자 프로세스로 띄우지 않아야 이 프로세스가 끝날 때 GPU 메모리가 모두 풀린다.
    os.environ["VLLM_ENABLE_V1_MULTIPROCESSING"] = "0"
    try:
        generate = generator(engine(options, sleep_mode=False), options.stop_ids)
        connection.send(("ready", None))
        while (request := connection.recv()) is not None:
            connection.send(("answers", generate(*request)))
    except EOFError:
        return
    except Exception:
        connection.send(("error", traceback.format_exc()))


class VllmProcess:
    """생성할 때만 vLLM을 별도 프로세스로 띄우고, 끝나면 프로세스를 끝내 GPU를 비운다.

    재우기 기능이 안 되는 곳에서 쓴다. 단계마다 모델을 다시 올리는 시간이 더 든다.
    """

    def __init__(
        self,
        options: Options,
        target: Callable[[Connection, Options], None] = serve,
        wake_seconds: float = WAKE_SECONDS,
    ) -> None:
        self._options = options
        self._wake_seconds = wake_seconds
        self._target = target
        self._process: BaseProcess | None = None
        self._connection: Connection | None = None

    def wake(self) -> None:
        context = multiprocessing.get_context("spawn")
        mine, theirs = context.Pipe()
        self._process = context.Process(target=self._target, args=(theirs, self._options))
        self._process.start()
        # 이쪽 끝을 닫아야 프로세스가 죽었을 때 받기가 끊김(EOFError)으로 끝난다.
        theirs.close()
        self._connection = mine
        # 끝내지 않고 나가면 multiprocessing이 받기를 기다리는 자식을 끝없이 기다린다.
        atexit.register(self.sleep)
        if not mine.poll(self._wake_seconds):
            self.sleep()
            raise RuntimeError(f"vLLM 프로세스가 {self._wake_seconds}초 안에 뜨지 않았다")
        self._receive()

    def generate(self, prompts: list[list[int]], n: int, max_tokens: int, adapter: Any) -> Answers:  # noqa: ANN401
        if self._connection is None:
            raise RuntimeError("vLLM 프로세스가 떠 있지 않다")
        self._connection.send((prompts, n, max_tokens, adapter))
        answers: Answers = self._receive()
        return answers

    def sleep(self) -> None:
        if self._process is None or self._connection is None:
            return
        with contextlib.suppress(OSError):
            self._connection.send(None)
        self._process.join(STOP_SECONDS)
        if self._process.is_alive():
            self._process.kill()
            self._process.join()
        self._connection.close()
        self._process = self._connection = None
        atexit.unregister(self.sleep)

    def _receive(self) -> Any:  # noqa: ANN401
        if self._connection is None:
            raise RuntimeError("vLLM 프로세스가 떠 있지 않다")
        try:
            kind, value = self._connection.recv()
        except EOFError as error:
            self.sleep()
            raise RuntimeError("vLLM 프로세스가 답 없이 끝났다") from error
        if kind == "error":
            self.sleep()
            raise RuntimeError(f"vLLM 프로세스 오류:\n{value}")
        return value
