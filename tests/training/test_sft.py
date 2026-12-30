"""풀이 예시 고르기와 아주 작은 Gemma 4로 SFT를 끝까지 돌리기."""

import json
from importlib.util import find_spec
from pathlib import Path

import pytest
import yaml

from tests.training.samples import broken, clean
from tests.training.test_mapping_reward import answer as mapped
from tests.training.test_mapping_reward import problem as mapping
from tests.training.test_sample import answer, task
from training.problem import save_problems
from training.roles import Role, Task
from training.sample import record
from training.sft import balance, choose, fit, keep_checkpoints, load_config

ROOT = Path(__file__).resolve().parents[2]


def rows() -> list[dict[str, object]]:
    return [
        record(task(broken()), 0, answer(), [5, 5, 5, 5], finished=True),
        record(task(broken()), 1, answer(), [6, 6], finished=True),
        record(task(broken()), 2, answer(), [6, 6], finished=True),
        record(task(broken()), 3, answer(cause="단위 착오"), [7], finished=True),
        record(task(broken()), 4, answer(), [8], finished=False),
    ]


def test_the_shortest_right_answers_are_chosen_once_each() -> None:
    chosen = choose([task(broken())], rows(), per_problem=2)
    assert [completion for _, completion in chosen] == [[6, 6], [5, 5, 5, 5]]


def test_problems_outside_the_training_file_are_not_used() -> None:
    assert choose([task(clean())], rows(), per_problem=2) == []


def test_answers_are_graded_again_with_the_current_scores() -> None:
    # 옛 점수표로는 원인이 틀려도 3점 만점이 아니었지만 solved로 기록됐다.
    old = record(task(broken()), 0, answer(cause="단위 착오"), [9], finished=True) | {
        "solved": True
    }
    assert choose([task(broken())], [old], per_problem=1) == []


def test_mapping_answers_are_chosen_the_same_way() -> None:
    problem = mapping("C02")
    one = Task(
        Role.MAPPING, problem.id, problem.corp_code, problem.messages(), problem.model_dump_json()
    )
    rows = [
        record(one, 0, mapped("C02"), [1, 1], finished=True),
        record(one, 1, mapped("C01"), [2], finished=True),
    ]
    assert choose([one], rows, per_problem=1) == [(one, [1, 1])]


def mapped_task(number: int, match: str | None) -> Task:
    problem = mapping(match).model_copy(update={"id": f"M{number}"})
    return Task(
        Role.MAPPING, problem.id, problem.corp_code, problem.messages(), problem.model_dump_json()
    )


def test_none_examples_are_cut_to_the_share_of_none_problems() -> None:
    """맞힌 답만 모으면 "해당 없음" 예시가 문제 비율보다 많아진다. 문제 비율로 줄인다."""
    tasks = [mapped_task(i, None if i < 5 else "C02") for i in range(10)]
    rows = [
        record(t, 0, mapped(None), [i] * (i + 1), finished=True) for i, t in enumerate(tasks[:5])
    ]
    rows.append(record(tasks[5], 0, mapped("C02"), [9], finished=True))
    rows.append(record(tasks[6], 0, mapped("C02"), [9, 9], finished=True))
    chosen = balance(choose(tasks, rows, per_problem=2), tasks)
    # 문제의 절반이 "해당 없음"이니 짝 있는 예시 2개에 "해당 없음" 예시도 짧은 것부터 2개.
    assert [task.id for task, _ in chosen] == ["M0", "M1", "M5", "M6"]


def test_balance_keeps_none_examples_that_are_not_too_many() -> None:
    tasks = [mapped_task(0, None), mapped_task(1, "C02"), mapped_task(2, "C02")]
    rows = [record(t, 0, mapped(json.loads(t.problem)["match"]), [1], finished=True) for t in tasks]
    chosen = choose(tasks, rows, per_problem=1)
    assert balance(chosen, tasks) == chosen


def test_balance_none_is_read_from_the_config(tmp_path: Path) -> None:
    config = tmp_path / "sft.yaml"
    config.write_text("model: m\noutput_dir: o\nlora: {}\nsft: {}\nbalance_none: true\n", "utf-8")
    assert load_config(config).balance_none


def test_examples_longer_than_the_limit_are_left_out_not_cut() -> None:
    """끝을 자르면 답이 빠진 생각만 배운다. 넘치는 예시는 통째로 빼고 수를 센다."""
    data = [
        {"input_ids": [1, 2, 3], "completion_mask": [0, 1, 1]},
        {"input_ids": [1, 2, 3, 4, 5, 6], "completion_mask": [0, 1, 1, 1, 1, 1]},
        {"input_ids": [1, 2, 3, 4, 5], "completion_mask": [0, 1, 1, 1, 1]},
    ]
    kept, dropped = fit(data, 5)
    assert kept == [data[0], data[2]]
    assert dropped == 1
    assert fit(data, None) == (data, 0)


def test_checkpoints_of_other_examples_are_set_aside(tmp_path: Path) -> None:
    """예시 묶음이 바뀌면 이어 하지 않는다. 순서가 달라 이미 본 예시를 다시 보거나 건너뛴다."""
    picked = {"examples": 3, "problems": 3, "tokens": 30, "too_long": 0}
    (tmp_path / "checkpoint-20").mkdir()
    assert keep_checkpoints(tmp_path, picked)
    (tmp_path / "examples.json").write_text(json.dumps(picked), encoding="utf-8")
    assert keep_checkpoints(tmp_path, picked)
    assert (tmp_path / "checkpoint-20").is_dir()
    old = {"examples": 4, "problems": 4, "tokens": 40}
    (tmp_path / "examples.json").write_text(json.dumps(old), encoding="utf-8")
    assert not keep_checkpoints(tmp_path, picked)
    assert not (tmp_path / "checkpoint-20").exists()
    assert (tmp_path / "stale-checkpoint-20").is_dir()


needs_trl = pytest.mark.skipif(find_spec("trl") is None, reason="학습 도구가 없다")


@needs_trl
@pytest.mark.parametrize("quantized", [False, True])
def test_sft_trains_only_on_the_answer_and_saves_an_adapter(
    tiny: Path, tmp_path: Path, quantized: bool
) -> None:
    from peft import PeftModel
    from transformers import Gemma4ForConditionalGeneration

    from training.grpo import read_tokenizer
    from training.sft import examples, load_config, main

    tokenizer = read_tokenizer(str(tiny))
    reply = tokenizer.encode(f"<|channel>thought\n짧게<channel|>{answer()}<turn|>")
    save_problems(tmp_path / "train.jsonl", [broken()])
    elsewhere = clean().model_copy(update={"id": "E1", "corp_code": "00000002"})
    save_problems(tmp_path / "eval.jsonl", [elsewhere])
    lines = [
        json.dumps(record(task(broken()), 0, answer(), reply, finished=True), ensure_ascii=False)
    ]
    (tmp_path / "answers.jsonl").write_text("\n".join(lines), encoding="utf-8")

    settings = json.loads(load_config(ROOT / "training/configs/sft.yaml").model_dump_json())
    settings |= {
        "model": str(tiny),
        "train_file": str(tmp_path / "train.jsonl"),
        "eval_file": str(tmp_path / "eval.jsonl"),
        "answers": [str(tmp_path / "answers.jsonl")],
        "output_dir": str(tmp_path / "sft"),
        "gpu_memory_fraction": None,
        "experts_4bit": quantized,
    }
    settings["sft"] |= {
        "bf16": False,
        "use_cpu": True,
        "model_init_kwargs": {"dtype": "float32"},
        "gradient_accumulation_steps": 1,
        # 48GB 설정처럼 4비트 전문가 층과 함께 켠다.
        "gradient_checkpointing": quantized,
        "max_steps": 2,
    }
    path = tmp_path / "sft.yaml"
    path.write_text(yaml.safe_dump(settings), encoding="utf-8")
    assert main([str(path)]) == 0

    (example,) = examples([(task(broken()), list(reply))], tokenizer)
    assert sum(example["completion_mask"]) == len(reply)
    assert example["input_ids"][-len(reply) :] == list(reply)
    picked = json.loads((tmp_path / "sft" / "examples.json").read_text(encoding="utf-8"))
    assert picked["examples"] == 1
    base = Gemma4ForConditionalGeneration.from_pretrained(tiny)
    PeftModel.from_pretrained(base, tmp_path / "sft" / "adapter")


@needs_trl
def test_sft_resumes_after_a_stop(tiny: Path, tmp_path: Path) -> None:
    from training.grpo import read_tokenizer
    from training.sft import load_config, main

    tokenizer = read_tokenizer(str(tiny))
    reply = tokenizer.encode(f"<|channel>thought\n짧게<channel|>{answer()}<turn|>")
    save_problems(tmp_path / "train.jsonl", [broken()])
    save_problems(tmp_path / "eval.jsonl", [])
    line = json.dumps(record(task(broken()), 0, answer(), reply, finished=True), ensure_ascii=False)
    (tmp_path / "answers.jsonl").write_text(line, encoding="utf-8")
    settings = json.loads(load_config(ROOT / "training/configs/sft.yaml").model_dump_json())
    settings |= {
        "model": str(tiny),
        "train_file": str(tmp_path / "train.jsonl"),
        "eval_file": str(tmp_path / "eval.jsonl"),
        "answers": [str(tmp_path / "answers.jsonl")],
        "output_dir": str(tmp_path / "sft"),
        "gpu_memory_fraction": None,
        "experts_4bit": False,
    }
    settings["sft"] |= {
        "bf16": False,
        "use_cpu": True,
        "model_init_kwargs": {"dtype": "float32"},
        "gradient_accumulation_steps": 1,
        "gradient_checkpointing": False,
        "max_steps": 1,
        "save_steps": 1,
    }
    path = tmp_path / "sft.yaml"
    path.write_text(yaml.safe_dump(settings), encoding="utf-8")
    assert main([str(path)]) == 0
    settings["sft"]["max_steps"] = 3
    path.write_text(yaml.safe_dump(settings), encoding="utf-8")
    assert main([str(path)]) == 0
    state = json.loads((tmp_path / "sft" / "checkpoint-3" / "trainer_state.json").read_text())
    # 처음부터 다시 했다면 기록이 1단계부터 다시 쌓여 1단계가 두 번 나온다.
    steps = [row["step"] for row in state["log_history"] if "loss" in row]
    assert steps == [1, 2, 3]


@needs_trl
def test_an_eval_company_in_the_training_file_is_an_error(tmp_path: Path) -> None:
    from training.sft import main

    save_problems(tmp_path / "train.jsonl", [broken()])
    save_problems(tmp_path / "eval.jsonl", [clean()])
    settings = yaml.safe_load((ROOT / "training/configs/sft.yaml").read_text(encoding="utf-8"))
    settings |= {
        "train_file": str(tmp_path / "train.jsonl"),
        "eval_file": str(tmp_path / "eval.jsonl"),
    }
    path = tmp_path / "sft.yaml"
    path.write_text(yaml.safe_dump(settings), encoding="utf-8")
    with pytest.raises(ValueError, match="00000001"):
        main([str(path)])
