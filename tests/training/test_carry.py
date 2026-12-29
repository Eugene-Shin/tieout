"""마감에 멈춘 학습을 다른 컴퓨터로 옮기는 묶음."""

import zipfile
from pathlib import Path

import pytest

from training.carry import MANIFEST, main


def folder(tmp_path: Path) -> Path:
    root = tmp_path / "tieout-pilot"
    files = {
        "data/training/main/train.jsonl": "{}",
        "data/training/runs/sample-train/answers.jsonl": '{"id": "P1"}',
        "data/training/runs/main/checkpoint-40/adapter_model.safetensors": "weights",
        "data/training/runs/main/checkpoint-80/optimizer.pt": "state",
        "data/training/runs/main/checkpoint-80/trainer_state.json": '{"global_step": 80}',
        "result/grpo.log": f"loading {Path.home()}/tieout-pilot/cache/x",
        "state/sft.done": "",
        "state/plan-approved": "",
        "state/pilot-start.yaml": "init_adapter: x",
        "state/install.done": "abc",
        "state/download-26b.done": "",
        "state/gpu-check.done": "",
        "cache/huggingface/model.safetensors": "big",
        ".venv/bin/python": "",
        "DEADLINE": "2026-12-31T10:00:00+09:00",
    }
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def test_the_carry_holds_the_run_but_not_the_model_or_machine_steps(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = folder(tmp_path)
    assert main(["pack", str(root), "carry.zip"]) == 0
    names = set(zipfile.ZipFile(root / "carry.zip").namelist())
    assert {
        "data/training/main/train.jsonl",
        "data/training/runs/main/checkpoint-80/optimizer.pt",
        "state/sft.done",
        "state/pilot-start.yaml",
        MANIFEST,
    } <= names
    assert not {n for n in names if n.startswith(("cache/", ".venv/"))}
    for redo in ("install", "download-26b", "gpu-check"):
        assert f"state/{redo}.done" not in names
    assert "DEADLINE" not in names
    assert "state/plan-approved" not in names
    log = zipfile.ZipFile(root / "carry.zip").read("result/grpo.log").decode()
    assert str(Path.home()) not in log
    assert "main: 마지막 체크포인트 80단계" in capsys.readouterr().out


def test_a_key_in_a_log_stops_the_carry(tmp_path: Path) -> None:
    root = folder(tmp_path)
    (root / "result/grpo.log").write_text("OPENROUTER_API_KEY=sk-or-v1-abcdefghijkl", "utf-8")
    with pytest.raises(SystemExit):
        main(["pack", str(root), "carry.zip"])
    assert not (root / "carry.zip").exists()


def test_the_moved_files_are_checked_against_the_list(tmp_path: Path) -> None:
    root = folder(tmp_path)
    assert main(["pack", str(root), "carry.zip"]) == 0
    there = tmp_path / "there"
    zipfile.ZipFile(root / "carry.zip").extractall(there)
    assert main(["verify", str(there)]) == 0
    (there / "data/training/runs/main/checkpoint-80/optimizer.pt").write_text("x", "utf-8")
    with pytest.raises(SystemExit):
        main(["verify", str(there)])
