"""전원이 갑자기 꺼진 뒤 남는 파일(반만 쓴 줄, 반만 저장한 체크포인트)로도 이어 한다."""

import json
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from training.durable import (
    COMPLETE,
    keep_complete,
    last_checkpoint,
    read_jsonl,
    recover_folder,
    replace_folder,
    write_atomic,
)


def test_a_half_written_last_line_is_dropped(tmp_path: Path) -> None:
    path = tmp_path / "answers.jsonl"
    path.write_text('{"id": "P1"}\n{"id": "P2"}\n{"id": "P', encoding="utf-8")
    assert read_jsonl(path) == [{"id": "P1"}, {"id": "P2"}]
    path.write_text('{"id": "P1"}\n{"id\n{"id": "P2"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="2번째"):
        read_jsonl(path)


def test_a_problem_with_only_some_answers_saved_is_solved_again(tmp_path: Path) -> None:
    path = tmp_path / "answers.jsonl"
    rows = [{"id": "P1", "k": 0}, {"id": "P1", "k": 1}, {"id": "P2", "k": 0}]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows) + '{"id": "P2", "k', "utf-8")
    assert keep_complete(path, 2) == {"P1"}
    assert read_jsonl(path) == rows[:2]
    assert path.read_text(encoding="utf-8").endswith("\n")


def test_a_half_saved_checkpoint_is_skipped_for_the_one_before(tmp_path: Path) -> None:
    def checkpoint(step: int, state: str = "{}", weights: bytes = b"w") -> None:
        folder = tmp_path / f"checkpoint-{step}"
        folder.mkdir()
        (folder / "adapter_model.safetensors").write_bytes(weights)
        (folder / "trainer_state.json").write_text(state, encoding="utf-8")

    checkpoint(10)
    checkpoint(20, weights=b"")
    checkpoint(30, state='{"global_st')
    assert last_checkpoint(tmp_path) == str(tmp_path / "checkpoint-10")
    assert (tmp_path / "broken-checkpoint-30").is_dir()
    assert (tmp_path / "broken-checkpoint-20").is_dir()
    assert last_checkpoint(tmp_path / "none") is None


def test_the_best_adapter_is_never_left_half_replaced(tmp_path: Path) -> None:
    target = tmp_path / "best-adapter"

    def save(text: str) -> object:
        def write(path: Path) -> None:
            path.mkdir()
            (path / "adapter_model.safetensors").write_text(text, encoding="utf-8")

        return write

    replace_folder(target, save("first"))
    replace_folder(target, save("second"))
    assert (target / "adapter_model.safetensors").read_text(encoding="utf-8") == "second"
    # 바꾸는 도중 꺼짐: 옛 것을 옮겼고 새 것은 다 썼다.
    target.rename(tmp_path / "best-adapter.tmp")
    (tmp_path / "best-adapter.old").mkdir()
    recover_folder(target)
    assert (target / COMPLETE).is_file()
    assert not (tmp_path / "best-adapter.old").exists()
    # 새 것을 쓰는 도중 꺼짐: 옛 것으로 돌아간다.
    target.rename(tmp_path / "best-adapter.old")
    (tmp_path / "best-adapter.tmp").mkdir()
    recover_folder(target)
    assert (target / "adapter_model.safetensors").read_text(encoding="utf-8") == "second"
    assert not (tmp_path / "best-adapter.tmp").exists()


WRITER = """
import sys
from pathlib import Path
from training.durable import write_atomic
n = 0
while True:
    n += 1
    write_atomic(Path(sys.argv[1]), '{"n": %d, "pad": "%s"}' % (n, "x" * 200000))
"""


def test_a_file_rewritten_while_killed_still_reads(tmp_path: Path) -> None:
    """고쳐 쓰는 도중 kill -9 해도 파일은 예전 것이든 새 것이든 온전하다."""
    path = tmp_path / "timing.json"
    write_atomic(path, '{"n": 0}')
    root = Path(__file__).resolve().parents[2]
    for wait in (0.05, 0.2, 0.4):
        process = subprocess.Popen(  # noqa: S603
            [sys.executable, "-c", WRITER, str(path)], cwd=root
        )
        time.sleep(wait)
        process.send_signal(signal.SIGKILL)
        process.wait()
        assert "n" in json.loads(path.read_text(encoding="utf-8"))
