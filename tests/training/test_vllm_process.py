"""재우기 기능이 안 되는 곳에서 vLLM을 생성할 때만 별도 프로세스로 띄우고 끝낸다."""

import os
import threading
from multiprocessing import Pipe
from types import SimpleNamespace
from typing import Any

import pytest

from tests.training import fake_vllm
from training import rollout
from training.rollout import Options, VllmProcess, start_vllm

OPTIONS = Options(max_model_len=64, memory=0.5, stop_ids=[1, 106], lora=True)


def test_each_wake_starts_a_new_process_and_sleep_ends_it() -> None:
    process = VllmProcess(OPTIONS, fake_vllm.serve)
    pids = []
    for step in range(2):
        process.wake()
        answers = process.generate([[5, 6], [7]], 2, 16, step)
        assert answers == [[([answers[0][0][0][0], 1, 106, step], [-1.0])] * 2] * 2
        pids.append(answers[0][0][0][0])
        process.sleep()
    assert len(set(pids)) == 2
    assert os.getpid() not in pids
    process.sleep()


@pytest.mark.parametrize(("memory", "message"), [(0.9, "올리기 실패"), (0.0, "답 없이 끝났다")])
def test_a_process_that_fails_to_start_is_reported(memory: float, message: str) -> None:
    process = VllmProcess(Options(64, memory, [1], True), fake_vllm.serve)
    with pytest.raises(RuntimeError, match=message):
        process.wake()
    # 실패한 뒤에도 다시 띄울 수 있다.
    with pytest.raises(RuntimeError, match="떠 있지 않다"):
        process.generate([[1]], 1, 1, None)


def test_a_process_that_does_not_come_up_in_time_is_stopped() -> None:
    process = VllmProcess(Options(64, 0.7, [1], True), fake_vllm.serve, wake_seconds=0.5)
    with pytest.raises(RuntimeError, match="초 안에 뜨지 않았다"):
        process.wake()
    with pytest.raises(RuntimeError, match="떠 있지 않다"):
        process.generate([[1]], 1, 1, None)


def test_process_mode_builds_fewer_cuda_graphs(monkeypatch: pytest.MonkeyPatch) -> None:
    vllm = pytest.importorskip("vllm")
    seen: dict[str, Any] = {}
    monkeypatch.setattr(vllm, "LLM", lambda **options: seen.update(options))
    rollout.engine(OPTIONS, sleep_mode=False)
    assert seen["compilation_config"] == {"cudagraph_capture_sizes": [1, 2, 4, 8, 16, 32, 64]}
    assert "enable_sleep_mode" not in seen
    rollout.engine(OPTIONS, sleep_mode=True)
    assert seen["enable_sleep_mode"]


class Engine:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    def generate(self, prompts: list[dict[str, list[int]]], params: Any, **_: Any) -> list[Any]:  # noqa: ANN401
        if self.fail:
            raise ValueError("생성 실패")
        token = SimpleNamespace(logprob=-0.25)
        output = SimpleNamespace(token_ids=[9, 1], logprobs=[{9: token}, {1: token}])
        return [SimpleNamespace(outputs=[output] * params.n) for _ in prompts]


def run_serve(monkeypatch: pytest.MonkeyPatch, engine: Engine) -> tuple[Any, threading.Thread]:
    pytest.importorskip("vllm")
    seen: dict[str, bool] = {}

    def build(options: Options, *, sleep_mode: bool) -> Engine:
        seen["sleep_mode"] = sleep_mode
        return engine

    monkeypatch.setattr(rollout, "engine", build)
    monkeypatch.setenv("MASTER_PORT", "29500")
    mine, theirs = Pipe()
    thread = threading.Thread(target=rollout.serve, args=(theirs, OPTIONS))
    thread.start()
    kind, report = mine.recv()
    assert kind == "ready"
    assert report["utilization"] == 0.5
    assert report["engine_seconds"] >= 0
    assert seen == {"sleep_mode": False}
    assert "MASTER_PORT" not in os.environ
    assert os.environ["VLLM_ENABLE_V1_MULTIPROCESSING"] == "0"
    return mine, thread


def test_serve_answers_until_told_to_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    mine, thread = run_serve(monkeypatch, Engine())
    mine.send(([[3, 4]], 2, 8, None))
    assert mine.recv() == ("answers", [[([9, 1], [-0.25, -0.25])] * 2])
    mine.send(None)
    thread.join(5)
    assert not thread.is_alive()


def test_serve_sends_the_error_and_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    mine, thread = run_serve(monkeypatch, Engine(fail=True))
    mine.send(([[3]], 1, 8, None))
    kind, text = mine.recv()
    assert kind == "error"
    assert "생성 실패" in text
    thread.join(5)
    assert not thread.is_alive()


def test_serve_ends_when_the_trainer_is_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    mine, thread = run_serve(monkeypatch, Engine())
    mine.close()
    thread.join(5)
    assert not thread.is_alive()


def test_process_mode_is_chosen_by_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(rollout.MODE, "process")
    _, sleep, wake = start_vllm(64, 0.5, [1])
    assert isinstance(getattr(wake, "__self__", None), VllmProcess)
    sleep()


GIB = 1024**3


def test_the_share_comes_from_free_memory_not_a_fixed_ratio() -> None:
    # 12-29: 학습 모델이 18.5GB를 잡은 뒤 48GB 카드에 약 28.7GiB가 비어 있었다.
    share = rollout.utilization(int(28.7 * GIB), int(47.8 * GIB), spare_gib=2)
    assert share == pytest.approx((28.7 - 2) / 47.8)
    assert rollout.utilization(int(47 * GIB), int(47.8 * GIB), spare_gib=0) == 0.95
    with pytest.raises(RuntimeError, match="모자란다"):
        rollout.utilization(int(10 * GIB), int(47.8 * GIB), spare_gib=2)


def test_the_process_gets_the_share_from_free_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rollout, "_free_total", lambda: (int(26.5 * GIB), int(48 * GIB)))
    process = VllmProcess(OPTIONS, fake_vllm.serve)
    process.wake()
    assert process.report == {"memory": pytest.approx((26.5 - 2) / 48)}
    process.sleep()


def test_the_memory_report_names_the_cache_size(capsys: pytest.CaptureFixture[str]) -> None:
    cache = SimpleNamespace(num_gpu_blocks=1000, block_size=16)
    worker = SimpleNamespace(
        requested_memory=26 * GIB, available_kv_cache_memory_bytes=8 * GIB, total_consumed=18 * GIB
    )
    executor = SimpleNamespace(driver_worker=SimpleNamespace(worker=worker))
    llm = SimpleNamespace(
        llm_engine=SimpleNamespace(
            vllm_config=SimpleNamespace(cache_config=cache),
            engine_core=SimpleNamespace(engine_core=SimpleNamespace(model_executor=executor)),
        )
    )
    report = rollout.memory_report(llm, OPTIONS)
    assert report["kv_tokens"] == 16000
    assert report["longest_at_once"] == 250.0
    assert report["available_kv_cache_memory_gib"] == 8.0
    assert report["requested_memory_gib"] == 26.0
    assert "vLLM 메모리" in capsys.readouterr().out
    # 모르는 값은 빼고 비율만 남긴다.
    assert set(rollout.memory_report(object(), OPTIONS)) <= {
        "utilization",
        "free_gib_after_start",
        "total_gib",
    }


def test_eager_mode_builds_no_cuda_graphs(monkeypatch: pytest.MonkeyPatch) -> None:
    vllm = pytest.importorskip("vllm")
    seen: dict[str, Any] = {}
    monkeypatch.setattr(vllm, "LLM", lambda **options: seen.update(options))
    rollout.engine(Options(64, 0.5, [1], True, eager=True), sleep_mode=False)
    assert seen["enforce_eager"]
    assert "compilation_config" not in seen


@pytest.mark.parametrize("mode", ["process-eager", "process-offload"])
def test_every_process_mode_uses_a_process(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    monkeypatch.setenv(rollout.MODE, mode)
    _, sleep, wake = start_vllm(64, 0.5, [1])
    process = getattr(wake, "__self__", None)
    assert isinstance(process, VllmProcess)
    assert process._options.eager == (mode == "process-eager")
    sleep()


def test_a_failed_start_tells_how_much_memory_training_held(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """두 번째 올리기 실패의 원인을 가르도록, 띄우기 직전 빈 메모리와 torch 몫을 남긴다."""
    torch = pytest.importorskip("torch")
    monkeypatch.setattr(rollout, "_free_total", lambda: (int(30 * GIB), int(48 * GIB)))
    monkeypatch.setattr(torch.cuda, "memory_allocated", lambda: int(18.5 * GIB))
    monkeypatch.setattr(torch.cuda, "memory_reserved", lambda: int(19 * GIB))
    process = VllmProcess(OPTIONS, fake_vllm.serve)
    monkeypatch.setattr(rollout, "utilization", lambda *_: 0.9)
    with pytest.raises(RuntimeError, match="올리기 전 메모리") as error:
        process.wake()
    assert '"free_gib": 30.0' in str(error.value)
    assert '"torch_reserved_gib": 19.0' in str(error.value)
    assert '"utilization": 0.9' in str(error.value)
    assert "vLLM 올리기 전" in capsys.readouterr().out


def test_vllm_info_lines_are_shown_with_the_time() -> None:
    import logging

    logger = logging.getLogger("vllm")
    saved = logger.handlers[:], logger.level, logger.propagate
    logger.handlers.clear()
    try:
        rollout._show_vllm_log()
        assert logger.level == logging.INFO
        assert len(logger.handlers) == 1
        rollout._show_vllm_log()
        assert len(logger.handlers) == 1
    finally:
        logger.handlers[:], logger.level, logger.propagate = saved
