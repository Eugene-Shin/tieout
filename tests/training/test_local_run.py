"""실행 스크립트가 남의 작업을 방해하지 않고 멈추는지, 끊긴 곳부터 이어 가는지 가짜 도구로 본다."""

import os
import shutil
import signal
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

from tests.training.samples import broken, clean
from training.problem import save_problems

SCRIPT = Path(__file__).resolve().parents[2] / "training/local/run.sh"
STAGES = ["install", "download-small", "small", "download-26b", "quick", "measure"]
STAGES += ["download-fast", "answers", "sleep"]


class Machine:
    def __init__(self, folder: Path) -> None:
        self.root = folder / "tieout-pilot"
        self.windows = folder / "windows"
        self.tools = folder / "tools"
        for path in (self.root, self.windows, self.tools):
            path.mkdir()
        shutil.copy(SCRIPT, self.root / "run.sh")
        self.calls = folder / "calls.txt"
        self.gpu()
        self.program("uv", "echo uv $* >> $CALLS; mkdir -p .venv/bin; cp $TOOLS/python .venv/bin/")
        self.python("")

    def program(self, name: str, body: str) -> None:
        path = self.tools / name
        path.write_text(f"#!/bin/bash\n{body}\n", encoding="utf-8")
        path.chmod(0o755)

    def python(self, body: str) -> None:
        self.program("python", f"echo python $* >> $CALLS\n{body}")
        if (self.root / ".venv").exists():
            shutil.copy(self.tools / "python", self.root / ".venv/bin/python")

    def gpu(self, used: int = 996, load: int = 0, driver: str = "597.21") -> None:
        self.program(
            "nvidia-smi", f"echo 'NVIDIA RTX PRO 5000 Blackwell, 48935, {used}, {load}, {driver}'"
        )

    def start(self, **environment: str) -> subprocess.Popen[str]:
        return subprocess.Popen(  # noqa: S603
            ["/bin/bash", str(self.root / "run.sh")],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
            env={
                "PATH": f"{self.tools}:{os.environ['PATH']}",
                "HOME": str(self.root.parent),
                "CALLS": str(self.calls),
                "TOOLS": str(self.tools),
                "TIEOUT_UV": str(self.tools / "uv"),
                "TIEOUT_WINDOWS": str(self.windows),
                "TIEOUT_MIN_DISK_GB": "0",
                "TIEOUT_MIN_RAM_GB": "0",
                "TIEOUT_PAUSE": "0",
                **environment,
            },
        )

    def run(self, **environment: str) -> subprocess.CompletedProcess[str]:
        process = self.start(**environment)
        output, _ = process.communicate(timeout=60)
        return subprocess.CompletedProcess(process.args, process.returncode, output)

    def called(self) -> str:
        return self.calls.read_text(encoding="utf-8") if self.calls.exists() else ""

    def done(self) -> list[str]:
        return [s for s in STAGES if (self.root / "state" / f"{s}.done").exists()]


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    return Machine(tmp_path)


def test_every_stage_runs_once_and_the_result_is_one_file(machine: Machine) -> None:
    first = machine.run()
    assert first.returncode == 0, first.stdout
    assert machine.done() == STAGES
    with zipfile.ZipFile(machine.windows / "result.zip") as result:
        assert "result/summary.txt" in result.namelist()
        assert "result/measure.log" in result.namelist()

    machine.calls.unlink()
    assert machine.run().returncode == 0
    assert "training." not in machine.called()


@pytest.mark.parametrize(
    ("state", "message"),
    [
        ({"used": 9000}, "GPU를 다른 작업이 쓰고 있습니다"),
        ({"load": 80}, "GPU를 다른 작업이 쓰고 있습니다"),
        ({"driver": "572.10"}, "드라이버"),
    ],
)
def test_nothing_starts_when_the_gpu_is_not_ready(
    machine: Machine, state: dict[str, object], message: str
) -> None:
    machine.gpu(**state)  # type: ignore[arg-type]
    result = machine.run()
    assert result.returncode != 0
    assert message in result.stdout
    assert machine.called() == ""


@pytest.mark.parametrize("limit", ["TIEOUT_MIN_DISK_GB", "TIEOUT_MIN_RAM_GB"])
def test_nothing_starts_without_enough_room(machine: Machine, limit: str) -> None:
    result = machine.run(**{limit: "99999999"})
    assert result.returncode != 0
    assert "부족합니다" in result.stdout
    assert machine.called() == ""


def test_the_big_model_is_still_measured_when_the_small_one_fails(machine: Machine) -> None:
    machine.python('[[ "$*" == *local-small* ]] && { echo 이유; exit 3; }; exit 0')
    result = machine.run()
    assert result.returncode != 0
    assert machine.done() == [s for s in STAGES if s != "small"]
    with zipfile.ZipFile(machine.windows / "result.zip") as packed:
        assert "이유" in packed.read("result/small.log").decode()
        assert "small 실패" in packed.read("result/summary.txt").decode()

    # 다시 실행하면 실패한 단계만 한다.
    machine.calls.unlink()
    machine.python("")
    assert machine.run().returncode == 0
    assert machine.called().count("training.grpo") == 1


def test_measuring_waits_for_the_quick_check(machine: Machine) -> None:
    machine.python('[[ "$*" == *local-quick* ]] && exit 1; exit 0')
    assert machine.run().returncode != 0
    assert "local-measure" not in machine.called()


def test_the_home_folder_name_is_not_in_the_result(machine: Machine) -> None:
    machine.python('echo "$HOME/tieout-pilot/x"')
    machine.run()
    with zipfile.ZipFile(machine.windows / "result.zip") as packed:
        text = "".join(packed.read(n).decode() for n in packed.namelist())
    assert "~/tieout-pilot/x" in text
    assert str(machine.root.parent) not in text


def test_a_second_run_at_the_same_time_stops(machine: Machine) -> None:
    lock = machine.root / "state"
    lock.mkdir()
    with subprocess.Popen(["flock", str(lock / "lock"), "sleep", "5"]) as holder:  # noqa: S603, S607
        # 잠금을 잡을 때까지 기다린다.
        while (
            subprocess.run(["flock", "-n", str(lock / "lock"), "true"]).returncode  # noqa: S603, S607
            == 0
        ):
            pass
        result = machine.run()
        holder.terminate()
    assert result.returncode != 0
    assert "이미 실행 중" in result.stdout


def test_ctrl_c_stops_everything_and_keeps_finished_stages(machine: Machine) -> None:
    # 실제 학습처럼 멈춤 신호를 받으면 끝난다.
    machine.python('[[ "$*" == *local-quick* ]] && exec sleep 987; exit 0')
    process = machine.start()
    while "local-quick" not in machine.called():
        time.sleep(0.05)
    os.killpg(process.pid, signal.SIGINT)  # 터미널의 Ctrl+C는 모든 자식에게 간다.
    output, _ = process.communicate(timeout=20)
    assert process.returncode != 0
    assert "이어서" in output
    assert machine.done() == ["install", "download-small", "small", "download-26b"]
    assert (machine.windows / "result.zip").is_file()
    running = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True)  # noqa: S607
    assert "sleep 987" not in running.stdout.splitlines()


def test_the_packed_folder_is_enough_to_build_the_prompts(tmp_path: Path) -> None:
    """옮긴 컴퓨터에는 저장소가 없다. 압축 파일에 든 것만으로 문제를 만들고 채점해야 한다."""
    repository = tmp_path / "repository"
    source = SCRIPT.parents[2]
    subprocess.run(["git", "clone", "-q", source, repository], check=True)  # noqa: S603, S607
    shutil.copy(SCRIPT.with_name("pack.sh"), repository / "training/local/pack.sh")
    pilot = repository / "data/training/pilot"
    pilot.mkdir(parents=True)
    for name in ("train", "eval"):
        save_problems(pilot / f"{name}.jsonl", [broken(), clean()])
    archive = tmp_path / "pilot.zip"
    subprocess.run(  # noqa: S603
        ["/bin/bash", repository / "training/local/pack.sh", archive], check=True
    )
    moved = tmp_path / "moved"
    with zipfile.ZipFile(archive) as packed:
        packed.extractall(moved)
    code = (
        "from pathlib import Path\n"
        "from training.problem import __file__ as used, load_problems\n"
        "from training.rewards.verification import score\n"
        "assert Path(used).is_relative_to(Path.cwd())\n"
        "for p in load_problems(Path('data/training/pilot/train.jsonl')):\n"
        "    p.messages(), score(p, '{}')\n"
    )
    subprocess.run([sys.executable, "-c", code], cwd=moved, check=True)  # noqa: S603
