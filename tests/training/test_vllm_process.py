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
    assert mine.recv() == ("ready", None)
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
