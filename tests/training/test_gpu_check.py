"""긴 단계 전에 실제 GPU 점검을 돌려 vLLM을 띄울 방식을 고르고 시간을 남긴다."""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from training import gpu_check
from training.rollout import MODE

STEP = {"wake_seconds": 61.2, "sleep_seconds": 3.1, "free_gb": 30.5, "update_seconds": 40.0}


def fake_grpo(monkeypatch: pytest.MonkeyPatch, works: set[str], hang: bool = False) -> list[Any]:
    calls: list[Any] = []

    def run(command: list[str], env: dict[str, str], **_: object) -> Any:  # noqa: ANN401
        calls.append((command, env[MODE]))
        if hang:
            raise subprocess.TimeoutExpired(command, 1)
        override = Path(command[-1]).read_text(encoding="utf-8")
        run_dir = Path(override.removeprefix("output_dir: ").strip())
        ok = env[MODE] in works
        if ok:
            (run_dir / "adapter").mkdir()
            rows = [{**STEP, "wake_seconds": 90.0, "peak_gb": 41.0}, {**STEP, "peak_gb": 41.0}]
            (run_dir / "timing.jsonl").write_text(
                "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
            )
        load = {"vllm_start_seconds": 0.0, "model_load_seconds": 300.0}
        (run_dir / "load.json").write_text(json.dumps(load), encoding="utf-8")
        return subprocess.CompletedProcess(command, 0 if ok else 1)

    monkeypatch.setattr(subprocess, "run", run)
    return calls


def summary(folder: Path) -> list[dict[str, Any]]:
    return json.loads((folder / "summary.json").read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def test_sleep_mode_is_used_when_it_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = fake_grpo(monkeypatch, {"sleep", "process"})
    assert gpu_check.main([str(tmp_path), "a.yaml", "b.yaml"]) == 0
    assert [mode for _, mode in calls] == ["sleep"]
    assert calls[0][0][-3:-1] == ["a.yaml", "b.yaml"]
    assert (tmp_path / "mode").read_text(encoding="utf-8") == "sleep"
    out = capsys.readouterr().out
    assert "재우기 방식: 성공" in out
    assert "학습 모델 올리기 300.0초" in out
    assert "1단계 vLLM 올리기 90.0초" in out
    assert "2단계 vLLM 올리기 61.2초" in out


def test_process_mode_is_tried_when_sleep_mode_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = fake_grpo(monkeypatch, {"process"})
    assert gpu_check.main([str(tmp_path), "a.yaml"]) == 0
    assert [mode for _, mode in calls] == ["sleep", "process"]
    assert (tmp_path / "mode").read_text(encoding="utf-8") == "process"
    results = summary(tmp_path)
    assert [r["ok"] for r in results] == [False, True]
    assert results[0]["steps"] == []
    assert [step["wake_seconds"] for step in results[1]["steps"]] == [90.0, 61.2]


def test_nothing_is_chosen_when_every_mode_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "mode").write_text("sleep", encoding="utf-8")
    fake_grpo(monkeypatch, set(), hang=True)
    assert gpu_check.main([str(tmp_path), "a.yaml"]) == 1
    assert not (tmp_path / "mode").exists()
    assert "별도 프로세스 방식: 실패(코드 None" in capsys.readouterr().out
    assert [r["exit_code"] for r in summary(tmp_path)] == [None, None]
