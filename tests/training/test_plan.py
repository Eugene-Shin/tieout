"""시험 측정값으로 본 학습 설정을 정하는 계산."""

import json
from pathlib import Path

import pytest
import yaml

from tests.training.samples import broken, clean
from tests.training.test_mapping_reward import problem
from training.mapping import save_mapping
from training.plan import Plan, decide, describe, easy_causes, long_problems, main, refine
from training.problem import Cause, Problem, save_problems


def summary(**changes: object) -> dict[str, object]:
    base: dict[str, object] = {
        "problems": 128,
        "answers": 1024,
        "well_formed": 0.95,
        "false_alarm": 0.05,
        "tokens": {"mean": 6000},
        "tokens_per_second": 2000.0,
        "finished": 0.99,
        "finished_tokens": {"p99": 9000, "max": 9500},
        "solved_by_group": {"오류 없음": 0.99, "단위 착오": 0.97, "잘못된 계산식": 0.4},
    }
    return base | changes


def runs(folder: Path, sample: dict[str, object] | None, fast: bool = True) -> Path:
    def put(name: str, value: object) -> None:
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8")

    if sample is not None:
        put("sample-pilot/summary.json", sample)
    put("pilot-sft/examples.json", {"examples": 128, "problems": 64, "tokens": 128 * 8000})
    put(
        "pilot-sft/trainer_state.json",
        {"log_history": [{"num_tokens": 512_000}, {"train_runtime": 512.0}]},
    )
    if fast:
        steps = [{"generate_seconds": g, "update_seconds": 100} for g in (900, 200, 260)]
        put("pilot-grpo/timing.jsonl", "\n".join(json.dumps(row) for row in steps))
        (folder / "pilot-grpo" / "adapter").mkdir()
    return folder


def train(count: int = 3000) -> list[Problem]:
    problems = [clean(), broken(), broken().model_copy(update={"cause": Cause.UNIT})]
    return [problems[i % 3].model_copy(update={"id": f"P{i}"}) for i in range(count)]


def test_every_finished_answer_fits_under_the_answer_length(tmp_path: Path) -> None:
    plan = decide(runs(tmp_path, summary()), train(), 120)
    # 9,500 × 1.1 = 10,450 → 1,024 단위로 올림
    assert plan.max_completion_length == 11264
    assert plan.generator == "vllm"
    assert plan.sft
    assert not plan.warnings


def test_many_unfinished_answers_raise_a_warning(tmp_path: Path) -> None:
    plan = decide(runs(tmp_path, summary(finished=0.9)), train(), 120)
    assert any("되풀이" in warning for warning in plan.warnings)


def test_switching_models_is_its_own_line_in_the_estimate(tmp_path: Path) -> None:
    folder = runs(tmp_path, summary())
    steps = [
        {"generate_seconds": g, "update_seconds": 100, "wake_seconds": w, "sleep_seconds": 5}
        for g, w in ((900, 150), (200, 60), (260, 70))
    ]
    timing = "\n".join(json.dumps(row) for row in steps)
    (folder / "pilot-grpo/timing.jsonl").write_text(timing, encoding="utf-8")
    check = [
        {"mode": "sleep", "ok": False},
        {
            "mode": "process",
            "ok": True,
            "model_load_seconds": 300.0,
            "steps": [{"wake_seconds": 150.0, "sleep_seconds": 4.0}, {"wake_seconds": 61.0}],
        },
    ]
    (folder / "gpu-check").mkdir()
    (folder / "gpu-check/summary.json").write_text(json.dumps(check), encoding="utf-8")
    (folder / "gpu-check/mode").write_text("process", encoding="utf-8")
    plan = decide(folder, train(), 120)
    # 한 단계 330초 중 70초(중앙값, 첫 단계 제외)가 vLLM을 올리고 내리는 시간이다.
    assert plan.step_seconds == 330
    assert plan.switch_seconds == 70
    assert plan.hours["grpo"] == round(500 * 260 / 3600, 1)
    assert plan.hours["switch"] == round(500 * 70 / 3600, 1)
    text = describe(plan)
    assert "모델 전환" in text
    assert "vLLM 방식: 별도 프로세스" in text
    assert "첫 올리기 150.0초, 두 번째 61.0초" in text
    assert "학습 모델 올리기 300.0초" in text


def test_steps_come_from_the_data_not_from_the_clock(tmp_path: Path) -> None:
    plan = decide(runs(tmp_path, summary()), train(), 120)
    # 단위 착오(1/3)는 95% 넘게 맞혀 빠진다. 남은 2,000문제를 한 번씩, 단계마다 4문제.
    assert plan.dropped_causes == ["단위 착오"]
    assert plan.grpo_problems == 2000
    assert plan.grpo_steps == 500
    assert plan.step_seconds == 330
    assert plan.hours["grpo"] == round(500 * 330 / 3600, 1)
    # 시험에서 풀지 않은 학습 문제를 모두 푼다.
    assert plan.sample_problems == 3000 - 128


@pytest.mark.parametrize(("count", "steps"), [(40, 100), (8000, 1500)])
def test_the_step_count_has_a_floor_and_a_ceiling(tmp_path: Path, count: int, steps: int) -> None:
    plan = decide(runs(tmp_path, summary(solved_by_group={})), train(count), 120)
    assert plan.grpo_steps == steps


def test_without_fast_generation_the_slow_step_is_used_with_a_warning(tmp_path: Path) -> None:
    plan = decide(runs(tmp_path, summary(), fast=False), train(), 120)
    assert plan.generator == "trainer"
    assert plan.step_seconds == 2050
    assert any("느린 방식" in warning for warning in plan.warnings)


def test_without_any_vllm_measurement_rental_is_suggested(tmp_path: Path) -> None:
    plan = decide(runs(tmp_path, None, fast=False), train(), 120)
    assert (plan.generator, plan.sft, plan.max_completion_length) == ("trainer", False, 4096)
    assert any("GPU 임대" in warning for warning in plan.warnings)


def test_few_examples_skip_sft(tmp_path: Path) -> None:
    folder = runs(tmp_path, summary())
    (folder / "pilot-sft" / "examples.json").write_text(json.dumps({"examples": 0}))
    plan = decide(folder, train(), 120)
    assert not plan.sft
    assert plan.sample_problems == 0


def test_the_plan_files_are_written(tmp_path: Path) -> None:
    folder = runs(tmp_path / "runs", summary())
    problems = tmp_path / "main"
    unit = broken().model_copy(update={"id": "U", "cause": Cause.UNIT})
    save_problems(problems / "train.jsonl", [clean(), broken(), unit])
    save_problems(problems / "eval.jsonl", [clean()])
    assert main([str(folder), "--problems", str(problems)]) == 0
    plan = folder / "plan"
    grpo = yaml.safe_load((plan / "grpo.yaml").read_text(encoding="utf-8"))
    assert grpo["init_adapter"] == str(folder / "sft" / "adapter")
    assert grpo["grpo"]["max_completion_length"] == 11264
    assert grpo["grpo"]["lr_scheduler_type"] == "cosine"
    assert grpo["grpo"]["warmup_steps"] == 5
    assert (grpo["patience"], grpo["grpo"]["eval_steps"]) == (4, 40)
    assert grpo["generator"] == "vllm"
    kept = [json.loads(line)["id"] for line in (plan / "grpo-train.jsonl").read_text().splitlines()]
    assert kept == ["P1", "P2"]
    args = (plan / "sample-train.args").read_text(encoding="utf-8").split()
    assert args[:2] == ["--start", "128"]
    assert "GRPO" in (plan / "plan.md").read_text(encoding="utf-8")
    assert Plan(**json.loads((plan / "plan.json").read_text(encoding="utf-8")))


def test_problems_always_solved_in_sampling_leave_grpo(tmp_path: Path) -> None:
    folder = runs(tmp_path / "runs", summary(solved_by_group={}))
    problems = tmp_path / "main"
    save_problems(problems / "train.jsonl", train(1000))
    save_problems(problems / "eval.jsonl", [clean()])
    assert main([str(folder), "--problems", str(problems)]) == 0

    def answers(name: str, rows: list[tuple[str, bool]]) -> None:
        lines = [
            json.dumps({"id": i, "solved": solved, "finished": True, "group": "단위 착오"})
            for i, solved in rows
        ]
        (folder / name).mkdir(exist_ok=True)
        (folder / name / "answers.jsonl").write_text("\n".join(lines), encoding="utf-8")

    # 시험에서 8개 모두 맞힌 문제와 학습 표본에서 4개 모두 맞힌 문제는 GRPO에서 신호가 없다.
    answers("sample-pilot", [(f"P{i}", True) for i in range(200) for _ in range(8)])
    answers(
        "sample-train", [(f"P{i}", i % 2 == 0 or n > 0) for i in range(200, 1000) for n in range(4)]
    )
    assert main([str(folder), "--problems", str(problems), "--refine"]) == 0
    plan = folder / "plan"
    kept = [json.loads(line)["id"] for line in (plan / "grpo-train.jsonl").read_text().splitlines()]
    assert len(kept) == 400
    assert all(int(i[1:]) % 2 for i in kept)
    grpo = yaml.safe_load((plan / "grpo.yaml").read_text(encoding="utf-8"))
    assert (grpo["grpo"]["max_steps"], grpo["grpo"]["warmup_steps"]) == (100, 5)
    decided = json.loads((plan / "plan.json").read_text(encoding="utf-8"))
    assert (decided["grpo_problems"], decided["grpo_steps"]) == (400, 100)
    assert "모두 맞힌" in (plan / "plan.md").read_text(encoding="utf-8")


def test_refining_twice_changes_nothing(tmp_path: Path) -> None:
    folder = runs(tmp_path / "runs", summary(solved_by_group={}))
    problems = tmp_path / "main"
    save_problems(problems / "train.jsonl", train(30))
    save_problems(problems / "eval.jsonl", [clean()])
    main([str(folder), "--problems", str(problems)])
    (folder / "sample-train").mkdir()
    row = {"id": "P0", "solved": True, "finished": True, "group": "오류 없음"}
    rows = [json.dumps(row) for _ in range(4)]
    (folder / "sample-train" / "answers.jsonl").write_text("\n".join(rows), encoding="utf-8")
    refine(folder, problems)
    first = (folder / "plan" / "plan.md").read_text(encoding="utf-8")
    refine(folder, problems)
    assert (folder / "plan" / "plan.md").read_text(encoding="utf-8") == first


def test_the_pilot_grpo_length_follows_the_answers(tmp_path: Path) -> None:
    folder = runs(tmp_path / "runs", summary())
    out = tmp_path / "length.yaml"
    assert main([str(folder), "--grpo-length", str(out)]) == 0
    assert yaml.safe_load(out.read_text(encoding="utf-8")) == {
        "grpo": {"max_completion_length": 11264}
    }


def test_without_answers_the_pilot_grpo_length_is_not_written(tmp_path: Path) -> None:
    out = tmp_path / "length.yaml"
    assert main([str(runs(tmp_path / "runs", None)), "--grpo-length", str(out)]) == 0
    assert not out.exists()


def test_an_old_pilot_summary_still_names_the_easy_causes() -> None:
    assert easy_causes({"solved_by_cause": {"단위 착오": 0.97, "오류 없음": 1.0}}) == ["단위 착오"]


def test_a_cause_whose_answers_are_mostly_cut_is_solved_again_longer(tmp_path: Path) -> None:
    folder = runs(tmp_path / "runs", summary(solved_by_group={}))
    problems = train(6)
    rows = [
        # 단위 착오(P2, P5)는 답이 대부분 잘렸고, P5는 그래도 맞힌 답이 하나 있다.
        {"id": "P2", "group": "단위 착오", "finished": False, "solved": False},
        {"id": "P5", "group": "단위 착오", "finished": False, "solved": False},
        {"id": "P5", "group": "단위 착오", "finished": True, "solved": True},
        {"id": "P1", "true_cause": "전기 수치 복사", "finished": True, "solved": False},
    ]
    (folder / "sample-train").mkdir()
    lines = "\n".join(json.dumps(row, ensure_ascii=False) for row in rows)
    (folder / "sample-train" / "answers.jsonl").write_text(lines, encoding="utf-8")
    assert [p.id for p in long_problems(folder, problems)] == ["P2"]


def test_mapping_problems_are_mixed_in_when_present(tmp_path: Path) -> None:
    folder = runs(tmp_path / "runs", summary(solved_by_group={}))
    problems = tmp_path / "data" / "main"
    save_problems(problems / "train.jsonl", train(300))
    save_problems(problems / "eval.jsonl", [clean()])
    mapping = [problem("C02").model_copy(update={"id": f"M{n}"}) for n in range(2000)]
    save_mapping(tmp_path / "data" / "mapping" / "train.jsonl", mapping)
    save_mapping(tmp_path / "data" / "mapping" / "eval.jsonl", mapping[:1])
    assert main([str(folder), "--problems", str(problems)]) == 0
    plan = folder / "plan"
    grpo = yaml.safe_load((plan / "grpo.yaml").read_text(encoding="utf-8"))
    assert "train_file" not in grpo
    assert {role: files["share"] for role, files in grpo["roles"].items()} == {
        "원인 추정": 0.15,
        "항목 매핑": 0.85,
    }
    sft = yaml.safe_load((plan / "sft.yaml").read_text(encoding="utf-8"))
    assert sft["roles"]["항목 매핑"]["answers"] == [
        str(folder / "sample-mapping" / "answers.jsonl")
    ]
    assert "--role 항목 매핑" in (plan / "sample-mapping.args").read_text(encoding="utf-8")
    # 매핑 1,000개를 모두 맞혔다. 남은 1,000개 ÷ 0.85와 원인 300개 ÷ 0.15 중 작은 쪽.
    (folder / "sample-mapping").mkdir()
    solved = [
        {"id": f"M{n}", "solved": True, "finished": True} for n in range(1000) for _ in range(4)
    ]
    lines = "\n".join(json.dumps(row) for row in solved)
    (folder / "sample-mapping" / "answers.jsonl").write_text(lines, encoding="utf-8")
    refined = refine(folder, problems)
    assert refined.grpo_problems == round(1000 / 0.85)
    assert len((plan / "grpo-mapping.jsonl").read_text().splitlines()) == 1000
