"""긴 단계 전에 실제 GPU 점검을 돌려 vLLM을 띄울 방식을 고르고 시간과 메모리를 남긴다."""

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from training import gpu_check
from training.courtesy import YIELD_CODE
from training.rollout import MODE, MODES

STEP = {
    "wake_seconds": 61.2,
    "sleep_seconds": 3.1,
    "free_gb": 30.5,
    "free_gb_before": 29.4,
    "update_seconds": 40.0,
    "peak_gb": 41.0,
}
MEMORY = 'vLLM 메모리: {"utilization": 0.557, "kv_tokens": 120000, "longest_at_once": 3.3}'
FAILURE = "ValueError: No available memory for the cache blocks."


def fake_runs(monkeypatch: pytest.MonkeyPatch, works: set[str]) -> list[tuple[str, list[str]]]:
    monkeypatch.setattr(gpu_check, "on_wsl", lambda: False)
    calls: list[tuple[str, list[str]]] = []

    def run(command: list[str], env: dict[str, str], log: Path, _: float) -> int | None:
        grpo = "training.grpo" in command
        mode = env[MODE] if grpo else "sample"
        calls.append((mode, command))
        if not grpo:
            run_dir = Path(command[command.index("training.sample") + 2])
        else:
            override = Path(command[-1]).read_text(encoding="utf-8")
            run_dir = Path(override.removeprefix("output_dir: ").strip())
        ok = mode in works
        log.write_text(f"{MEMORY}\n" + ("" if ok else f"Traceback\n  ...\n{FAILURE}\n"))
        if ok and grpo:
            (run_dir / "adapter").mkdir()
            rows = [{**STEP, "wake_seconds": 90.0}, STEP]
            (run_dir / "timing.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
            metrics = [{"loss": 0.1}, {"sampling/logp_difference/mean": 0.0421}]
            (run_dir / "metrics.jsonl").write_text("".join(json.dumps(r) + "\n" for r in metrics))
            load = {"vllm_start_seconds": 0.0, "model_load_seconds": 26.1}
            (run_dir / "load.json").write_text(json.dumps(load))
        if ok and not grpo:
            (run_dir / "summary.json").write_text("{}")
        return 0 if ok else None if mode == "process-offload" else 1

    monkeypatch.setattr(gpu_check, "run", run)
    return calls


def summary(folder: Path) -> list[dict[str, Any]]:
    return json.loads((folder / "summary.json").read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def main(folder: Path) -> int:
    return gpu_check.main([str(folder), "--sample", "train.jsonl", "a.yaml", "b.yaml"])


def test_the_first_mode_that_works_is_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = fake_runs(monkeypatch, {"sleep", "process"})
    assert main(tmp_path) == 0
    assert [mode for mode, _ in calls] == ["sleep"]
    assert calls[0][1][-3:-1] == ["a.yaml", "b.yaml"]
    assert (tmp_path / "mode").read_text(encoding="utf-8") == "sleep"
    out = capsys.readouterr().out
    assert "재우기 방식: 성공" in out
    assert "학습 모델 올리기 26.1초" in out
    assert "1단계 vLLM 올리기 90.0초(올리기 전 빈 메모리 29.4GB)" in out
    assert "2단계 vLLM 올리기 61.2초" in out
    assert "KV 캐시 120000토큰(가장 긴 답 3.3개 동시)" in out
    assert "로그 확률 차이 평균 0.042" in out


def test_modes_are_tried_in_order_and_failures_keep_their_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = fake_runs(monkeypatch, {"process-eager"})
    assert main(tmp_path) == 0
    assert [mode for mode, _ in calls] == ["sleep", "process", "process-eager"]
    assert (tmp_path / "mode").read_text(encoding="utf-8") == "process-eager"
    results = summary(tmp_path)
    assert [r["ok"] for r in results] == [False, False, True]
    assert results[1]["reason"] == FAILURE
    assert results[1]["memory"][0]["kv_tokens"] == 120000
    assert [step["wake_seconds"] for step in results[2]["steps"]] == [90.0, 61.2]


def test_sampling_alone_goes_on_when_no_training_mode_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = fake_runs(monkeypatch, {"sample"})
    assert main(tmp_path) == gpu_check.SAMPLE_ONLY
    assert [mode for mode, _ in calls] == [*MODES, "sample"]
    sample = calls[-1][1]
    assert sample[sample.index("--max-tokens") + 1] == "64"
    assert (tmp_path / "mode").read_text(encoding="utf-8") == "process"
    assert summary(tmp_path)[3]["reason"] == "시간 초과"


def test_nothing_is_chosen_when_every_check_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "mode").write_text("sleep", encoding="utf-8")
    fake_runs(monkeypatch, set())
    assert main(tmp_path) == 1
    assert not (tmp_path / "mode").exists()
    assert "vLLM만(학습 모델 없이) 방식: 실패(코드 1" in capsys.readouterr().out


def test_a_check_that_yields_the_gpu_is_tried_again_later(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """다른 작업에 양보하고 끝난 점검은 실패가 아니다. run.sh가 GPU가 빈 뒤 다시 돌린다."""
    calls = fake_runs(monkeypatch, set())
    real = gpu_check.run

    def run(command: list[str], env: dict[str, str], log: Path, limit: float) -> int | None:
        code = real(command, env, log, limit)
        return YIELD_CODE if env[MODE] == "process" else code

    monkeypatch.setattr(gpu_check, "run", run)
    assert main(tmp_path) == YIELD_CODE
    assert [mode for mode, _ in calls] == ["sleep", "process"]
    assert not (tmp_path / "mode").exists()


def test_a_silent_hang_is_stopped_and_output_is_kept(tmp_path: Path) -> None:
    log = tmp_path / "log"
    command = [sys.executable, "-c", "import time; print('시작', flush=True); time.sleep(30)"]
    assert gpu_check.run(command, {}, log, 1) is None
    assert log.read_text(encoding="utf-8") == "시작\n"
    assert gpu_check.run([sys.executable, "-c", "raise SystemExit(4)"], {}, log, 10) == 4


def test_the_reason_is_the_last_error_line(tmp_path: Path) -> None:
    log = tmp_path / "log"
    log.write_text("a\nRuntimeError: 첫째\nb\nValueError: 둘째\n끝\n", encoding="utf-8")
    assert gpu_check.reason(log) == "ValueError: 둘째"
    log.write_text("그냥 끝남\n", encoding="utf-8")
    assert gpu_check.reason(log) == "그냥 끝남"
    assert gpu_check.reason(tmp_path / "없음") == ""


def test_on_wsl_the_mode_that_worked_comes_first_and_sleep_is_not_tried(tmp_path: Path) -> None:
    from training.gpu_check import modes, on_wsl

    assert modes(wsl=False) == MODES
    assert modes(wsl=True) == ("process-offload", "process", "process-eager")
    version = tmp_path / "version"
    version.write_text("Linux version 6.6.87.2-microsoft-standard-WSL2", encoding="utf-8")
    assert on_wsl(version)
    version.write_text("Linux version 6.8.0-49-generic", encoding="utf-8")
    assert not on_wsl(version)
