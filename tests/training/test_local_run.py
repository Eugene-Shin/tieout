"""실행 스크립트가 남의 작업을 방해하지 않고 멈추는지, 끊긴 곳부터 이어 가는지 가짜 도구로 본다."""

import contextlib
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
STAGES = [
    "install",
    "download-26b",
    "download-fast",
    "gpu-check",
    "sample-pilot",
    "pilot-sft",
    "pilot-grpo",
]
MAIN = [
    "download-26b",
    "download-fast",
    "gpu-check",
    "plan",
    "sample-train",
    "refine",
    "sft",
    "eval-base",
    "eval-sft",
    "grpo",
    "eval-final",
    "same-1110",
]
PLAN = (
    'if [[ "$*" == *training.plan* && "$*" != *--out* ]]; then mkdir -p data/training/runs/plan; '
    'echo \'{"sft": SFT, "max_completion_length": 8192}\' > data/training/runs/plan/plan.json; '
    "echo '--start 128 --limit 10' > data/training/runs/plan/sample-train.args; "
    "echo 설정 > data/training/runs/plan/plan.md; fi"
)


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

    def start(self, *args: str, **environment: str) -> subprocess.Popen[str]:
        return subprocess.Popen(  # noqa: S603
            ["/bin/bash", str(self.root / "run.sh"), *args],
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
                "TIEOUT_GPU_WAIT_LIMIT": "0",
                "TIEOUT_GPU_WAIT_STEP": "1",
                **environment,
            },
        )

    def run(self, *args: str, **environment: str) -> subprocess.CompletedProcess[str]:
        process = self.start(*args, **environment)
        output, _ = process.communicate(timeout=60)
        return subprocess.CompletedProcess(process.args, process.returncode, output)

    def called(self) -> str:
        return self.calls.read_text(encoding="utf-8") if self.calls.exists() else ""

    def approve(self) -> None:
        """확인 지점을 이미 지난 것으로 둔다."""
        (self.root / "state").mkdir(exist_ok=True)
        (self.root / "state/plan-approved").touch()

    def done(self) -> list[str]:
        stages = dict.fromkeys(STAGES + MAIN)
        return [s for s in stages if (self.root / "state" / f"{s}.done").exists()]


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    return Machine(tmp_path)


def test_every_stage_runs_once_and_the_result_is_one_file(machine: Machine) -> None:
    first = machine.run()
    assert first.returncode == 0, first.stdout
    assert machine.done() == STAGES
    assert "training.plan" in machine.called()
    with zipfile.ZipFile(machine.windows / "result.zip") as result:
        assert "result/summary.txt" in result.namelist()
        assert "result/sample-pilot.log" in result.namelist()

    machine.calls.unlink()
    assert machine.run().returncode == 0
    assert "training.sample" not in machine.called()


def test_grpo_starts_from_the_sft_adapter_when_there_is_one(machine: Machine) -> None:
    adapter = "data/training/runs/pilot-sft/adapter"
    machine.python(f'[[ "$*" == *training.sft* ]] && mkdir -p {adapter}; exit 0')
    assert machine.run().returncode == 0
    grpo = next(line for line in machine.called().splitlines() if "training.grpo" in line)
    assert "pilot-start.yaml" in grpo
    assert adapter in (machine.root / "state/pilot-start.yaml").read_text(encoding="utf-8")


def test_grpo_is_still_measured_when_sft_fails(machine: Machine) -> None:
    machine.python('[[ "$*" == *training.sft* ]] && { echo 이유; exit 3; }; exit 0')
    result = machine.run()
    assert result.returncode != 0
    assert machine.done() == [s for s in STAGES if s != "pilot-sft"]
    grpo = next(line for line in machine.called().splitlines() if "training.grpo" in line)
    assert "pilot-start.yaml" not in grpo
    with zipfile.ZipFile(machine.windows / "result.zip") as packed:
        assert "이유" in packed.read("result/pilot-sft.log").decode()
        assert "pilot-sft 실패" in packed.read("result/summary.txt").decode()

    # 다시 실행하면 실패한 단계만 한다.
    machine.calls.unlink()
    machine.python("")
    assert machine.run().returncode == 0
    assert machine.called().count("training.sft") == 1
    assert "training.grpo" not in machine.called()


def test_sft_waits_for_the_answers(machine: Machine) -> None:
    machine.python('[[ "$*" == *training.sample* ]] && exit 1; exit 0')
    assert machine.run().returncode != 0
    assert "training.sft" not in machine.called()


def test_token_ids_are_left_out_of_the_result(machine: Machine) -> None:
    row = '{"id": "P1", "content": "{}", "completion_ids": [1, 2, 3]}'
    folder = "data/training/runs/sample-pilot"
    machine.python(f"mkdir -p {folder}; echo '{row}' > {folder}/answers.jsonl")
    machine.run()
    with zipfile.ZipFile(machine.windows / "result.zip") as packed:
        saved = packed.read("result/sample-pilot/answers.jsonl").decode()
    assert '"content": "{}"' in saved
    assert "completion_ids" not in saved


@pytest.mark.parametrize(("sft", "stages"), [("true", MAIN), ("false", None)])
def test_the_main_run_follows_the_plan(
    machine: Machine, sft: str, stages: list[str] | None
) -> None:
    machine.python(PLAN.replace("SFT", sft))
    machine.approve()
    result = machine.run("main")
    assert result.returncode == 0, result.stdout
    skipped = {"sample-train", "refine", "sft", "eval-sft"}
    assert machine.done() == ["install", *(stages or [s for s in MAIN if s not in skipped])]
    assert "설정" in result.stdout
    calls = machine.called()
    assert "--start 128 --limit 10" in calls if sft == "true" else "--start" not in calls
    assert "--adapter data/training/runs/main/adapter" in calls


def test_the_main_run_continues_where_it_stopped(machine: Machine) -> None:
    machine.python(
        PLAN.replace("SFT", "true") + '\n[[ "$*" == *training.grpo* ]] && exec sleep 987; exit 0'
    )
    machine.approve()
    process = machine.start("main")
    while "training.grpo" not in machine.called():
        time.sleep(0.05)
    os.killpg(process.pid, signal.SIGINT)
    process.communicate(timeout=20)
    assert machine.done() == [
        "install",
        "download-26b",
        "download-fast",
        "gpu-check",
        "plan",
        "sample-train",
        "refine",
        "sft",
        "eval-base",
        "eval-sft",
    ]

    machine.calls.unlink()
    machine.python("")
    assert machine.run("main").returncode == 0
    assert [line.split()[2] for line in machine.called().splitlines()] == [
        "training.preflight",
        "training.grpo",
        "training.sample",
        "training.first_answers",
        "training.first_answers",
    ]


def test_an_unknown_command_stops(machine: Machine) -> None:
    result = machine.run("mian")
    assert result.returncode != 0
    assert "모르는 명령" in result.stdout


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
    machine.python('[[ "$*" == *training.sample* ]] && exec sleep 987; exit 0')
    process = machine.start()
    while "training.sample" not in machine.called():
        time.sleep(0.05)
    os.killpg(process.pid, signal.SIGINT)  # 터미널의 Ctrl+C는 모든 자식에게 간다.
    output, _ = process.communicate(timeout=20)
    assert process.returncode != 0
    assert "이어서" in output
    assert machine.done() == ["install", "download-26b", "download-fast", "gpu-check"]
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


def test_nothing_runs_on_the_gpu_when_a_package_name_is_missing(machine: Machine) -> None:
    machine.python('[[ "$*" == *training.preflight* ]] && { echo "rollout.py:114 없음"; exit 1; }')
    result = machine.run()
    assert result.returncode != 0
    assert "rollout.py:114 없음" in result.stdout
    assert "결과 파일을 보내 주세요" in result.stdout
    assert machine.done() == ["install"]
    assert (machine.windows / "result.zip").exists()


def test_the_chosen_vllm_mode_is_passed_to_later_stages(machine: Machine) -> None:
    folder = "data/training/runs/gpu-check"
    machine.python(
        f'[[ "$*" == *training.gpu_check* ]] && mkdir -p {folder} && echo process > {folder}/mode\n'
        'echo "mode=$TIEOUT_VLLM" >> $CALLS'
    )
    result = machine.run()
    assert result.returncode == 0, result.stdout
    assert "vLLM 방식: process" in result.stdout
    calls = machine.called().splitlines()
    sample = calls.index(next(c for c in calls if "training.sample" in c))
    assert calls[sample + 1] == "mode=process"


def test_a_failed_gpu_check_stops_before_long_stages_and_estimates(machine: Machine) -> None:
    machine.python('[[ "$*" == *training.gpu_check* ]] && exit 1; exit 0')
    result = machine.run()
    assert result.returncode != 0
    assert machine.done() == ["install", "download-26b", "download-fast"]
    called = machine.called()
    assert "training.sample" not in called
    assert "training.grpo" not in called
    assert "training.plan" not in called
    assert "결과 파일을 보내 주세요" in result.stdout

    machine.calls.unlink()
    assert machine.run("main").returncode != 0
    assert "training.plan" not in machine.called()


def test_packages_are_installed_again_only_when_the_lock_changes(machine: Machine) -> None:
    (machine.root / "uv.lock").write_text("old", encoding="utf-8")
    machine.run()
    machine.run()
    assert machine.called().count("uv sync") == 1
    # 새 압축 파일을 덮어 풀면 의존성이 바뀌었을 수 있다.
    (machine.root / "uv.lock").write_text("new", encoding="utf-8")
    machine.run()
    assert machine.called().count("uv sync") == 2


def test_pilot_grpo_uses_the_answer_length_the_main_run_will_use(machine: Machine) -> None:
    # 본 학습과 같은 길이로 메모리와 한 단계 시간을 잰다.
    machine.python(
        '[[ "$*" == *--grpo-length* ]] && printf "grpo:\\n  max_completion_length: 12288\\n" '
        "> state/pilot-length.yaml; exit 0"
    )
    assert machine.run().returncode == 0
    grpo = next(line for line in machine.called().splitlines() if "training.grpo" in line)
    assert grpo.endswith("state/pilot-length.yaml")


def test_the_main_run_adds_mapping_and_long_answers_when_planned(machine: Machine) -> None:
    (machine.root / "data/training/mapping").mkdir(parents=True)
    (machine.root / "data/training/mapping/eval.jsonl").write_text("{}", encoding="utf-8")
    (machine.root / "data/training/mapping/eval-service.jsonl").write_text("{}", encoding="utf-8")
    (machine.root / "data/training/coverage").mkdir(parents=True)
    (machine.root / "data/training/coverage/questions-206.jsonl").write_text("{}", encoding="utf-8")
    (machine.root / "data/training/full-flow").mkdir(parents=True)
    (machine.root / "data/training/full-flow/questions.jsonl").write_text("{}", encoding="utf-8")
    (machine.root / "training/local").mkdir(parents=True)
    (machine.root / "training/local/measure_coverage.sh").write_text(
        'echo "$@" > coverage.args', encoding="utf-8"
    )
    machine.python(
        PLAN.replace("SFT", "true") + '\nif [[ "$*" == *training.plan* && "$*" != *--out* ]]; then '
        "echo '--role 항목 매핑' > data/training/runs/plan/sample-mapping.args; "
        "echo '{}' > data/training/runs/plan/long.jsonl; fi"
    )
    machine.approve()
    result = machine.run("main")
    assert result.returncode == 0, result.stdout
    states = {path.stem for path in (machine.root / "state").glob("*.done")}
    assert {"sample-mapping", "sample-long", "eval-base-mapping", "eval-final-service"} <= states
    assert {"same-1110", "flow-base", "flow-final"} <= states
    calls = machine.called()
    assert "data/training/runs/plan/long.jsonl data/training/runs/sample-long" in calls
    assert "--max-tokens 32768" in calls
    assert "--role 항목 매핑" in calls
    assert "full-flow/questions.jsonl data/training/runs/flow-final --adapter" in calls
    assert "coverage" in states
    assert (machine.root / "coverage.args").read_text(encoding="utf-8").split() == [
        "data/training/coverage/questions-206.jsonl",
        "result/coverage",
    ]


def test_mapping_can_be_sampled_before_the_causes(machine: Machine) -> None:
    """MAPPING_FIRST 파일이 있으면 매핑 답 모으기를 먼저 한다. 멈췄다 다시 시작해도 적용된다."""
    (machine.root / "data/training/mapping").mkdir(parents=True)
    machine.python(
        PLAN.replace("SFT", "true") + '\nif [[ "$*" == *training.plan* && "$*" != *--out* ]]; then '
        "echo '--role 항목 매핑' > data/training/runs/plan/sample-mapping.args; fi"
    )
    machine.approve()
    (machine.root / "MAPPING_FIRST").touch()
    result = machine.run("main")
    assert result.returncode == 0, result.stdout
    calls = machine.called()
    assert calls.index("runs/sample-mapping ") < calls.index("runs/sample-train ")


def test_the_run_waits_for_other_work_to_leave_the_gpu(machine: Machine) -> None:
    """다른 작업이 GPU를 쓰면 끝내지 않고 기다렸다가 시작한다. 바탕 사용량은 학습 코드에 넘긴다."""
    machine.program(
        "nvidia-smi",
        "n=$(cat $TOOLS/n 2> /dev/null || echo 0); echo $((n + 1)) > $TOOLS/n\n"
        "(( n < 2 )) && used=9000 || used=996\n"
        'echo "NVIDIA RTX PRO 5000 Blackwell, 48935, $used, 0, 597.21"',
    )
    machine.python('echo "baseline=$TIEOUT_GPU_BASELINE_MIB" >> $CALLS')
    result = machine.run(TIEOUT_GPU_WAIT_LIMIT="-1")
    assert result.returncode == 0, result.stdout
    assert "빌 때까지 기다립니다" in result.stdout
    assert "다른 작업은 건드리지 않습니다" in result.stdout
    assert "baseline=996" in machine.called()


def test_a_stage_that_yields_the_gpu_is_resumed_after_waiting(machine: Machine) -> None:
    machine.python(
        '[[ "$*" == *training.sample* && ! -f $TOOLS/yielded ]] && '
        "{ touch $TOOLS/yielded; exit 75; }; exit 0"
    )
    result = machine.run()
    assert result.returncode == 0, result.stdout
    assert "다른 작업에 GPU를 양보했습니다" in result.stdout
    assert machine.done() == STAGES
    assert machine.called().count("training.sample") == 2
    assert "기다린 시간" in (machine.root / "result/summary.txt").read_text(encoding="utf-8")


def test_the_pause_file_holds_the_gpu_stages(machine: Machine) -> None:
    (machine.root / "PAUSE").touch()
    result = machine.run()
    assert result.returncode != 0
    assert "멈춤 파일" in result.stdout
    assert machine.called() == ""


def test_the_pause_file_is_given_to_the_training_code(machine: Machine) -> None:
    machine.python('echo "pause=$TIEOUT_PAUSE_FILE" >> $CALLS')
    assert machine.run().returncode == 0
    assert f"pause={machine.root}/PAUSE" in machine.called()


def test_only_sampling_runs_when_grpo_fails_in_every_mode(machine: Machine) -> None:
    machine.python('[[ "$*" == *training.gpu_check* ]] && exit 3; exit 0')
    result = machine.run()
    assert result.returncode != 0
    assert "vLLM 답 만들기만 됩니다" in result.stdout
    assert machine.done() == [
        "install",
        "download-26b",
        "download-fast",
        "sample-pilot",
        "pilot-sft",
    ]
    called = machine.called()
    assert "--sample data/training/main/train.jsonl" in called
    assert "training.grpo" not in called

    machine.calls.unlink()
    assert machine.run("main").returncode != 0
    assert "training.plan" not in machine.called()


def test_the_main_run_stops_when_the_plan_says_so(machine: Machine) -> None:
    machine.python('[[ "$*" == *training.plan* ]] && exit 4; exit 0')
    result = machine.run("main")
    assert result.returncode != 0
    assert "본 학습을 시작하지 않았습니다" in result.stdout
    assert "training.sample" not in machine.called()
    assert "training.grpo" not in machine.called()


def test_the_main_run_stops_for_review_before_the_model_changes(machine: Machine) -> None:
    """답 모으기와 문제 다듬기까지만 하고 멈춘다. go로 이어 풀이 예시 학습과 GRPO를 한다."""
    machine.python(PLAN.replace("SFT", "true"))
    result = machine.run("main")
    assert result.returncode == 0, result.stdout
    assert "확인 지점에서 멈췄습니다" in result.stdout
    assert "bash run.sh go" in result.stdout
    assert machine.done() == [
        "install",
        "download-26b",
        "download-fast",
        "gpu-check",
        "plan",
        "sample-train",
        "refine",
    ]
    assert "training.sft" not in machine.called()
    assert "training.grpo" not in machine.called()

    # 다시 main을 돌려도 확인 전에는 넘어가지 않는다.
    assert "확인 지점에서 멈췄습니다" in machine.run("main").stdout
    result = machine.run("go")
    assert result.returncode == 0, result.stdout
    assert machine.done() == ["install", *MAIN]


def test_mapping_is_probed_before_the_plan(machine: Machine) -> None:
    (machine.root / "data/training/mapping").mkdir(parents=True)
    (machine.root / "data/training/mapping/train.jsonl").write_text("{}", encoding="utf-8")
    machine.python(PLAN.replace("SFT", "true"))
    assert machine.run("main").returncode == 0
    calls = machine.called().splitlines()
    probe = next(i for i, c in enumerate(calls) if "--probe" in c)
    sample = next(i for i, c in enumerate(calls) if "mapping-probe.jsonl data" in c)
    plan = next(i for i, c in enumerate(calls) if c.endswith("--pilot-problems 128"))
    assert probe < sample < plan
    assert "--answers 4 --max-tokens 16384" in calls[sample]
    assert "항목 매핑" in calls[sample]


def main_settings(machine: Machine) -> None:
    configs = machine.root / "training/configs"
    configs.mkdir(parents=True)
    (configs / "main-grpo.yaml").write_text(
        "grpo:\n  max_completion_length: 24576\n", encoding="utf-8"
    )


def test_the_main_settings_set_the_answer_length_of_grpo_and_the_evaluations(
    machine: Machine,
) -> None:
    main_settings(machine)
    machine.python(PLAN.replace("SFT", "true"))
    machine.approve()
    assert machine.run("main").returncode == 0
    calls = machine.called().splitlines()
    grpo = [line for line in calls if "training.grpo" in line]
    assert grpo
    assert grpo[0].endswith("data/training/runs/plan/grpo.yaml training/configs/main-grpo.yaml")
    evaluations = [line for line in calls if "runs/eval-" in line]
    assert evaluations
    assert all("--max-tokens 24576" in line for line in evaluations)


def test_an_evaluation_made_with_another_answer_length_is_measured_again(
    machine: Machine,
) -> None:
    """옮기기 전 상한(plan.json)으로 잰 평가 답을 새 상한의 답과 섞지 않는다."""
    main_settings(machine)
    old = machine.root / "data/training/runs/eval-base"
    old.mkdir(parents=True)
    (old / "answers.jsonl").write_text("{}\n", encoding="utf-8")
    (machine.root / "state").mkdir()
    (machine.root / "state/eval-base.done").touch()
    machine.python(PLAN.replace("SFT", "false"))
    machine.approve()
    assert machine.run("main").returncode == 0
    assert "data/training/runs/eval-base --answers 4 --max-tokens 24576" in machine.called()
    assert not (old / "answers.jsonl").exists()
    assert (old / "max-tokens").read_text(encoding="utf-8").strip() == "24576"
    # 같은 상한으로 다시 시작하면 끝난 평가를 다시 하지 않는다.
    machine.calls.unlink()
    assert machine.run("main").returncode == 0
    assert "runs/eval-base " not in machine.called()


def test_problems_kept_out_of_selection_compare_the_first_and_last_model(
    machine: Machine,
) -> None:
    final = machine.root / "data/training/final"
    final.mkdir(parents=True)
    (final / "unclear.jsonl").write_text("{}", encoding="utf-8")
    (final / "mapping-notes.jsonl").write_text("{}", encoding="utf-8")
    machine.python(PLAN.replace("SFT", "false"))
    machine.approve()
    assert machine.run("main").returncode == 0
    states = {path.stem for path in (machine.root / "state").glob("*.done")}
    assert {
        "compare-base-unclear",
        "compare-base-mapping-notes",
        "compare-final-unclear",
        "compare-final-mapping-notes",
    } <= states
    calls = machine.called()
    assert "data/training/final/mapping-notes.jsonl data/training/runs/compare-base-" in calls
    assert "--role 항목 매핑 --answers 1" in calls
    assert "--role 원인 추정 --answers 1" in calls
    assert "compare-final-unclear --role 원인 추정 --answers 1 --max-tokens 8192 --adapter" in calls


def test_at_the_deadline_the_run_saves_stops_and_packs_what_to_move(machine: Machine) -> None:
    """마감 전에 학습이 저장하고 코드 76으로 끝나면 다음 단계를 하지 않고 옮길 묶음을 만든다."""
    machine.python(
        PLAN.replace("SFT", "false")
        + '\n[[ "$*" == *training.grpo* ]] && exit 76'
        + '\n[[ "$*" == *training.carry* ]] && echo carry > carry.zip; exit 0'
    )
    machine.approve()
    (machine.root / "DEADLINE").write_text("2099-01-01T10:00:00+09:00\n", encoding="utf-8")
    result = machine.run("main")
    assert result.returncode == 0, result.stdout
    assert "마감 시각(2099-01-01T10:00:00+09:00)에 맞춰 저장하고 멈췄습니다" in result.stdout
    assert "grpo" not in machine.done()
    assert "eval-final" not in machine.called()
    assert "training.carry pack" in machine.called()
    assert (machine.windows / "carry.zip").is_file()


def test_after_the_deadline_no_new_stage_starts(machine: Machine) -> None:
    machine.python(PLAN.replace("SFT", "false"))
    machine.approve()
    result = machine.run("main", TIEOUT_DEADLINE="2000-01-01T00:00:00+09:00")
    assert result.returncode == 0, result.stdout
    assert "마감 시각(2000-01-01T00:00:00+09:00)이 지나 시작하지 않습니다" in result.stdout
    assert "training.gpu_check" not in machine.called()


def test_auto_continues_only_when_the_plan_passes_its_criteria(machine: Machine) -> None:
    machine.python(PLAN.replace("SFT", "true"))
    result = machine.run("auto")
    assert "확인 지점에서 멈췄습니다" in result.stdout
    plan = machine.root / "data/training/runs/plan/plan.json"
    plan.write_text('{"sft": true, "max_completion_length": 8192, "auto_ok": true}', "utf-8")
    result = machine.run("auto")
    assert result.returncode == 0, result.stdout
    assert "자동 진행 기준을 모두 넘었습니다" in result.stdout
    assert "training.grpo" in machine.called()


def test_sampling_ends_early_enough_to_leave_time_for_sft(machine: Machine) -> None:
    machine.python(PLAN.replace("SFT", "true"))
    machine.run("main", TIEOUT_DEADLINE="2099-01-01T10:00:00+09:00")
    assert "--until 2099-01-01T06:00:00+09:00" in machine.called()


def test_a_run_without_a_window_is_stopped_safely_and_its_log_is_kept(machine: Machine) -> None:
    """창 없이 돌린 학습을 bash run.sh stop 으로 끝낸다. 하위 프로세스까지 멈춘다."""
    machine.python(
        PLAN.replace("SFT", "false") + '\n[[ "$*" == *training.grpo* ]] && exec sleep 987; exit 0'
    )
    machine.approve()
    (machine.root / "run-main.log").write_text("창 없이 돌린 기록", encoding="utf-8")
    process = machine.start("main")
    while "training.grpo" not in machine.called():
        time.sleep(0.05)
    assert "이미 실행 중" in machine.run("main").stdout
    result = machine.run("stop")
    assert "끝났습니다" in result.stdout
    assert process.wait(timeout=20) != 0
    assert "grpo" not in machine.done()
    commands = []
    for cmdline in Path("/proc").glob("[0-9]*/cmdline"):
        with contextlib.suppress(OSError):
            commands.append(cmdline.read_bytes())
    assert b"sleep\x00987" not in b"\n".join(commands)
    names = zipfile.ZipFile(machine.root / "result.zip").namelist()
    assert "result/run-main.log" in names
    assert "실행 중인 학습이 없습니다" in machine.run("stop").stdout


def test_a_stage_killed_outright_is_redone_and_the_rest_goes_on(machine: Machine) -> None:
    """전원이 꺼진 것처럼 kill -9 해도 끝난 표시는 남지 않고, 다시 실행하면 잇는다."""
    machine.python(
        PLAN.replace("SFT", "false") + '\n[[ "$*" == *training.grpo* ]] && exec sleep 987; exit 0'
    )
    machine.approve()
    process = machine.start("main")
    while "training.grpo" not in machine.called():
        time.sleep(0.05)
    os.killpg(process.pid, signal.SIGKILL)
    process.wait(timeout=20)
    assert "grpo" not in machine.done()
    machine.python(PLAN.replace("SFT", "false"))
    result = machine.run("main")
    assert result.returncode == 0, result.stdout
    assert "grpo" in machine.done()
