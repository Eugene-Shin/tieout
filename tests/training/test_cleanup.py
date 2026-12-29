"""학습이 끝난 뒤 필요한 것만 하나로 모으고, 확인한 뒤에만 두 폴더를 지운다. 가짜 폴더로 본다."""

import fcntl
import hashlib
import zipfile
from pathlib import Path

import pytest

from training import cleanup


class Folders:
    def __init__(self, base: Path) -> None:
        self.home = base / "home" / "eugene"
        self.ubuntu = self.home / "tieout-pilot"
        self.windows = base / "c" / "tieout-pilot"
        self.archive = base / "keep" / "tieout-final.zip"
        runs = self.ubuntu / "data/training/runs"
        files = {
            "run.sh": "#!/bin/bash\n",
            "uv.lock": "lock\n",
            "training/configs/sft.yaml": "lr: 1\n",
            "data/training/main/train.jsonl": '{"id": 1}\n',
            "data/training/main/eval.jsonl": '{"id": 2}\n',
            "runs/main/best-adapter/adapter_model.safetensors": "weights",
            "runs/main/adapter/adapter_model.safetensors": "last",
            "runs/main/checkpoint-40/optimizer.pt": "x" * 5000,
            "runs/main/timing.jsonl": f'{{"path": "{self.home}/tieout-pilot"}}\n',
            "runs/eval-final/answers.jsonl": '{"text": "답", "completion_ids": [1, 2]}\n',
            "runs/plan/plan.md": "설정\n",
            "result/grpo.log": f"loaded {self.home}/tieout-pilot/cache\n",
            "result/gpu.csv": "time,mem\n",
            "state/grpo.done": "",
            "state/pilot-start.yaml": "init_adapter: x\n",
            "cache/huggingface/model.safetensors": "big model",
            ".venv/lib/python3.13/site-packages/torch-2.14.0.dist-info/METADATA": "m",
            ".venv/lib/python3.13/site-packages/vllm-0.35.0.dist-info/METADATA": "m",
            "tools/uv": "uv",
            "my-notes.txt": "내 메모\n",
        }
        for name, text in files.items():
            path = (
                (runs / name.removeprefix("runs/"))
                if name.startswith("runs/")
                else (self.ubuntu / name)
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.windows.mkdir(parents=True)
        (self.windows / "tieout-main-8.zip").write_bytes(b"zip")
        (self.windows / "result.zip").write_bytes(b"result")
        (self.windows / "사진.png").write_bytes(b"png")

    def collect(self, *extra: str) -> int:
        return cleanup.main(
            ["collect", str(self.ubuntu), str(self.windows), "--to", str(self.archive), *extra]
        )

    def delete(self, *extra: str) -> int:
        return cleanup.main(
            ["delete", str(self.ubuntu), str(self.windows), "--archive", str(self.archive), *extra]
        )

    def names(self) -> list[str]:
        with zipfile.ZipFile(self.archive) as archive:
            return archive.namelist()

    def read(self, name: str) -> str:
        with zipfile.ZipFile(self.archive) as archive:
            return archive.read(name).decode("utf-8")


@pytest.fixture
def folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Folders:
    made = Folders(tmp_path)
    monkeypatch.setenv("HOME", str(made.home))
    return made


def test_collect_keeps_what_is_needed_and_leaves_out_what_can_be_downloaded(
    folders: Folders, capsys: pytest.CaptureFixture[str]
) -> None:
    assert folders.collect() == 0
    names = folders.names()
    for kept in (
        "ubuntu/data/training/runs/main/best-adapter/adapter_model.safetensors",
        "ubuntu/data/training/runs/main/adapter/adapter_model.safetensors",
        "ubuntu/data/training/runs/eval-final/answers.jsonl",
        "ubuntu/data/training/runs/plan/plan.md",
        "ubuntu/training/configs/sft.yaml",
        "ubuntu/result/grpo.log",
        "ubuntu/state/pilot-start.yaml",
        "ubuntu/uv.lock",
        "ubuntu/my-notes.txt",
        "windows/사진.png",
        "MANIFEST.tsv",
    ):
        assert kept in names, kept
    assert not [n for n in names if "checkpoint-" in n or "cache/" in n or ".venv" in n]
    assert not [n for n in names if n.endswith(".zip") or n.startswith("ubuntu/tools")]
    # 모델 답은 원본 그대로 둔다.
    assert "completion_ids" in folders.read("ubuntu/data/training/runs/eval-final/answers.jsonl")
    packages = folders.read("packages.txt")
    assert "torch 2.14.0" in packages
    assert "vllm 0.35.0" in packages
    problems = folders.read("problems-sha256.txt")
    digest = hashlib.sha256(b'{"id": 1}\n').hexdigest()
    assert f"{digest}  data/training/main/train.jsonl" in problems
    assert "data/training/main/train.jsonl" not in "".join(names)
    assert "tieout-main-8.zip" in folders.read("windows-files.tsv")
    out = capsys.readouterr().out
    assert "checkpoint-40" in out
    assert "확인 완료" in out


def test_the_home_folder_name_is_left_out(folders: Folders) -> None:
    folders.collect()
    assert "eugene" not in folders.read("ubuntu/result/grpo.log")
    assert "~/tieout-pilot/cache" in folders.read("ubuntu/result/grpo.log")
    assert "eugene" not in folders.read("ubuntu/data/training/runs/main/timing.jsonl")
    assert "eugene" not in folders.read("MANIFEST.tsv")


def test_files_we_did_not_make_are_listed(folders: Folders) -> None:
    folders.collect()
    others = folders.read("not-ours.txt")
    assert "ubuntu/my-notes.txt" in others
    assert "windows/사진.png" in others
    assert "run.sh" not in others


def test_resume_checkpoints_are_kept_only_when_asked(folders: Folders) -> None:
    folders.collect("--with-checkpoints")
    assert "ubuntu/data/training/runs/main/checkpoint-40/optimizer.pt" in folders.names()


@pytest.mark.parametrize("inside", ["ubuntu", "windows"])
def test_the_archive_must_be_outside_both_folders(folders: Folders, inside: str) -> None:
    folders.archive = getattr(folders, inside) / "final.zip"
    with pytest.raises(SystemExit, match="밖에"):
        folders.collect()


def test_a_damaged_archive_is_caught(folders: Folders) -> None:
    folders.collect()
    (folders.ubuntu / "result/gpu.csv").write_text("changed\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="다릅니다"):
        folders.delete("--yes", "지우기")
    assert folders.ubuntu.exists()


def test_delete_needs_the_typed_answer(folders: Folders, monkeypatch: pytest.MonkeyPatch) -> None:
    folders.collect()
    monkeypatch.setattr("builtins.input", lambda _: "네")
    assert folders.delete() == 1
    assert folders.ubuntu.exists()
    assert folders.windows.exists()


def test_delete_removes_our_files_and_keeps_the_rest(
    folders: Folders, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    folders.collect()
    capsys.readouterr()
    monkeypatch.setattr("builtins.input", lambda _: "지우기")
    assert folders.delete() == 0
    out = capsys.readouterr().out
    assert "tieout-pilot" in out
    assert "MB" in out or "KB" in out
    assert sorted(p.name for p in folders.ubuntu.iterdir()) == ["my-notes.txt"]
    assert [p.name for p in folders.windows.iterdir()] == ["사진.png"]
    assert folders.archive.exists()


def test_delete_stops_while_training_runs(folders: Folders) -> None:
    folders.collect()
    lock = (folders.ubuntu / "state/lock").open("w")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        with pytest.raises(SystemExit, match="실행 중"):
            folders.delete("--yes", "지우기")
    finally:
        lock.close()
    assert (folders.ubuntu / "run.sh").exists()


def test_an_unfinished_stage_stops_collect(folders: Folders) -> None:
    (folders.ubuntu / "result/eval-final.log").write_text("시작\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="eval-final"):
        folders.collect()
    assert folders.collect("--allow-unfinished") == 0


@pytest.mark.parametrize("bad", ["", "/", "home"])
def test_a_wrong_folder_is_refused(folders: Folders, bad: str) -> None:
    target = {"": "", "/": "/", "home": str(folders.home)}[bad]
    with pytest.raises(SystemExit):
        cleanup.main(["collect", target, str(folders.windows), "--to", str(folders.archive)])


def test_a_link_that_points_elsewhere_is_refused(folders: Folders, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (folders.ubuntu / "result/link").symlink_to(elsewhere)
    with pytest.raises(SystemExit, match="링크"):
        folders.collect()
