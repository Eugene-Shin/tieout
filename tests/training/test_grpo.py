"""아주 작은 Gemma 4로 학습 코드를 끝까지 돌린다. 학습 도구가 없으면 건너뛴다.

uv sync --group train 뒤에 실행한다. GPU는 쓰지 않는다. 가중치가 무작위라 답은 모두 틀리므로
형식과 저장, 이어 하기만 확인한다.
"""

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.training.samples import broken, clean
from tests.training.test_mapping_reward import problem
from training.mapping import save_mapping
from training.problem import save_problems

pytest.importorskip("trl")

from peft import PeftModel
from transformers import Gemma4ForConditionalGeneration
from trl import GRPOConfig

from training.grpo import BestAdapter, RunConfig, load_config, main, read_tokenizer

ROOT = Path(__file__).resolve().parents[2]


def config_file(folder: Path, model: Path, **grpo: object) -> Path:
    save_problems(folder / "train.jsonl", [broken(), clean()])
    elsewhere = [
        p.model_copy(update={"id": f"E{p.id}", "corp_code": "00000002"})
        for p in (clean(), broken())
    ]
    save_problems(folder / "eval.jsonl", elsewhere)
    settings = json.loads(load_config(ROOT / "training/configs/pilot.yaml").model_dump_json())
    settings |= {
        "model": str(model),
        "train_file": str(folder / "train.jsonl"),
        "eval_file": str(folder / "eval.jsonl"),
        "output_dir": str(folder / "run"),
    }
    settings["grpo"] |= {
        "use_vllm": False,
        "bf16": False,
        "use_cpu": True,
        "model_init_kwargs": {"dtype": "float32"},
        "max_completion_length": 8,
        "num_generations": 2,
        "num_generations_eval": 2,
        "gradient_accumulation_steps": 2,
        "per_device_eval_batch_size": 2,
        "max_steps": 2,
        "save_steps": 1,
        "eval_steps": 1,
        **grpo,
    }
    path = folder / "config.yaml"
    path.write_text(yaml.safe_dump(settings), encoding="utf-8")
    return path


def test_a_company_in_both_files_is_an_error(tiny: Path, tmp_path: Path) -> None:
    path = config_file(tmp_path, tiny)
    save_problems(tmp_path / "eval.jsonl", [clean()])
    with pytest.raises(ValueError, match="00000001"):
        main(["train", str(path)])


def rollouts(folder: Path, name: str) -> list[dict[str, Any]]:
    text = (folder / "run" / f"rollouts-{name}.jsonl").read_text(encoding="utf-8")
    rows = [json.loads(line) for line in text.splitlines()]
    return [row for row in rows if not row["id"].startswith("E")]


def test_the_pilot_config_is_valid() -> None:
    config = load_config(ROOT / "training/configs/pilot.yaml")
    assert isinstance(config, RunConfig)
    assert config.grpo["num_generations"] == 8


def test_the_thought_is_separated_from_the_answer(tiny: Path) -> None:
    """대화 형식을 모르면 생각이 답에 섞여 모든 응답이 형식 위반이 된다."""
    from trl.chat_template_utils import parse_response

    tokenizer = read_tokenizer(str(tiny))
    prompt = tokenizer.apply_chat_template(
        [{"role": "user", "content": "문제"}],
        add_generation_prompt=True,
        enable_thinking=True,
        return_dict=False,
    )
    reply = tokenizer.encode("<|channel>thought\n생각<channel|>{}<turn|>", add_special_tokens=False)
    message = parse_response(tokenizer, reply, prefix=prompt)
    assert message["content"] == "{}"
    assert "생각" in message["reasoning_content"]


def test_training_saves_and_resumes(tiny: Path, tmp_path: Path) -> None:
    path = config_file(tmp_path, tiny)
    assert main(["train", str(path)]) == 0
    assert len(rollouts(tmp_path, "train")) == 4
    run = tmp_path / "run"
    assert (run / "checkpoint-2" / "optimizer.pt").is_file()

    path = config_file(tmp_path, tiny, max_steps=3)
    assert main(["train", str(path)]) == 0
    state = json.loads((run / "checkpoint-3" / "trainer_state.json").read_text(encoding="utf-8"))
    assert state["global_step"] == 3
    # 처음부터 다시 했다면 0단계부터 다시 쌓인다.
    assert [row["step"] for row in rollouts(tmp_path, "train")] == [0, 0, 1, 1, 2, 2]


def test_only_language_layers_are_trained(tiny: Path, tmp_path: Path) -> None:
    path = config_file(tmp_path, tiny, max_steps=1)
    assert main(["train", str(path)]) == 0
    base = Gemma4ForConditionalGeneration.from_pretrained(tiny)
    model = PeftModel.from_pretrained(base, tmp_path / "run" / "checkpoint-1")
    adapted = {name for name, _ in model.named_parameters() if "lora_" in name}
    assert adapted
    assert all("language_model.layers" in name for name in adapted)
    kinds = {name.split(".lora_")[0].rsplit(".", 1)[1] for name in adapted}
    assert kinds == {
        *("q_proj", "k_proj", "v_proj", "o_proj"),
        *("gate_proj", "up_proj", "down_proj"),
    }


def test_the_probe_answers_each_training_problem_eight_times(tiny: Path, tmp_path: Path) -> None:
    path = config_file(tmp_path, tiny)
    assert main(["probe", str(path)]) == 0
    rows = rollouts(tmp_path, "probe")
    assert sorted(row["id"] for row in rows) == ["P1"] * 8 + ["P2"] * 8
    assert not (tmp_path / "run" / "checkpoint-1").exists()


def test_a_model_with_4bit_experts_trains_and_resumes(tiny: Path, tmp_path: Path) -> None:
    path = config_file(tmp_path, tiny, max_steps=1)
    path.write_text(path.read_text(encoding="utf-8") + "experts_4bit: true\n", encoding="utf-8")
    assert main(["train", str(path)]) == 0
    text = path.read_text(encoding="utf-8").replace("max_steps: 1", "max_steps: 2")
    path.write_text(text, encoding="utf-8")
    assert main(["train", str(path)]) == 0
    assert [row["step"] for row in rollouts(tmp_path, "train")] == [0, 0, 1, 1]
    # 저장한 어댑터는 줄이지 않은 원본에 그대로 붙는다.
    base = Gemma4ForConditionalGeneration.from_pretrained(tiny)
    PeftModel.from_pretrained(base, tmp_path / "run" / "checkpoint-2")


def test_each_step_records_time_length_and_memory(tiny: Path, tmp_path: Path) -> None:
    path = config_file(tmp_path, tiny, eval_strategy="no", eval_on_start=False)
    assert main(["train", str(path)]) == 0
    lines = (tmp_path / "run" / "timing.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in lines]
    assert [row["step"] for row in rows] == [1, 2]
    for row in rows:
        assert row["generate_seconds"] > 0
        assert row["update_seconds"] > 0
        assert 2 <= row["tokens"] <= 16
        assert row["peak_gb"] == 0


def test_later_configs_override_earlier_ones(tmp_path: Path) -> None:
    change = tmp_path / "change.yaml"
    change.write_text("experts_4bit: true\ngrpo:\n  max_steps: 2\n", encoding="utf-8")
    config = load_config(ROOT / "training/configs/pilot.yaml", change)
    assert config.experts_4bit
    assert config.grpo["max_steps"] == 2
    assert config.grpo["num_generations"] == 8


def test_the_main_settings_override_the_plan(tmp_path: Path) -> None:
    """run.sh가 plan이 만든 grpo.yaml 뒤에 main-grpo.yaml을 읽는다."""
    configs = ROOT / "training/configs"
    plan = {"missed_rise_limit": None, "grpo": {"max_completion_length": 18432, "max_steps": 740}}
    path = tmp_path / "grpo.yaml"
    path.write_text(yaml.safe_dump(plan), encoding="utf-8")
    config = load_config(
        configs / "pilot.yaml", configs / "local-fast.yaml", path, configs / "main-grpo.yaml"
    )
    assert config.grpo["max_completion_length"] == 24576
    assert config.grpo["max_steps"] == 740
    assert not config.grpo["mask_truncated_completions"]
    assert config.soft_overlong_cache == 4096
    assert config.importance_correction
    assert config.missed_rise_limit == 0.06
    GRPOConfig(output_dir="unused", **{**config.grpo, "bf16": False, "use_cpu": True})


@pytest.mark.parametrize("name", ["small", "quick", "measure"])
def test_the_local_configs_are_valid(name: str) -> None:
    configs = ROOT / "training/configs"
    names = ["pilot.yaml", "local-48gb.yaml", f"local-{name}.yaml"]
    if name == "small":
        names.remove("local-48gb.yaml")
    config = load_config(*(configs / n for n in names))
    assert config.experts_4bit == (name != "small")
    assert config.grpo["use_vllm"] == (name == "small")
    settings = {**config.grpo, "bf16": False, "use_cpu": True}
    GRPOConfig(output_dir="unused", **settings)
    batch = config.grpo["per_device_train_batch_size"] * config.grpo["gradient_accumulation_steps"]
    assert batch % config.grpo["num_generations"] == 0


def test_the_best_adapter_is_kept_and_training_stops_when_eval_stalls(
    tiny: Path, tmp_path: Path
) -> None:
    """무작위 가중치라 보상이 늘 0이다. 첫 평가가 최고이고 그 뒤로 오르지 않는다."""
    path = config_file(tmp_path, tiny, max_steps=5, eval_on_start=False)
    path.write_text(path.read_text(encoding="utf-8") + "patience: 2\n", encoding="utf-8")
    assert main(["train", str(path)]) == 0
    run = tmp_path / "run"
    best = json.loads((run / "best.json").read_text(encoding="utf-8"))
    assert best["step"] == 1
    assert [row["step"] for row in best["history"]] == [1, 2, 3]
    assert (run / "best-adapter" / "adapter_config.json").is_file()
    # 5단계까지 가지 않고 3단계에서 멈췄다.
    assert (run / "checkpoint-3").is_dir()
    assert not (run / "checkpoint-4").exists()


def test_two_roles_are_trained_together_and_evaluated_apart(tiny: Path, tmp_path: Path) -> None:
    path = config_file(tmp_path, tiny, max_steps=1, eval_on_start=False)
    mapping = [problem("C02").model_copy(update={"id": f"M{n}"}) for n in range(4)]
    save_mapping(tmp_path / "mapping-train.jsonl", mapping)
    elsewhere = [p.model_copy(update={"corp_code": "00000003"}) for p in mapping[:2]]
    save_mapping(tmp_path / "mapping-eval.jsonl", elsewhere)
    settings = yaml.safe_load(path.read_text(encoding="utf-8"))
    cause = {"train": settings.pop("train_file"), "eval": settings.pop("eval_file"), "share": 0.5}
    mapped = {
        "train": str(tmp_path / "mapping-train.jsonl"),
        "eval": str(tmp_path / "mapping-eval.jsonl"),
        "share": 0.5,
    }
    settings["roles"] = {"원인 추정": cause, "항목 매핑": mapped}
    path.write_text(yaml.safe_dump(settings, allow_unicode=True), encoding="utf-8")
    assert main(["train", str(path)]) == 0
    best = json.loads((tmp_path / "run" / "best.json").read_text(encoding="utf-8"))
    (entry,) = best["history"]
    assert set(entry["roles"]) == {"원인 추정", "항목 매핑"}
    rows = (tmp_path / "run" / "rollouts-train.jsonl").read_text(encoding="utf-8").splitlines()
    assert {json.loads(row)["role"] for row in rows} == {"원인 추정", "항목 매핑"}


def test_a_config_needs_files_for_some_role() -> None:
    settings = load_config(ROOT / "training/configs/pilot.yaml").model_copy(
        update={"train_file": None}
    )
    with pytest.raises(ValueError, match="roles"):
        settings.role_files()


def test_none_chosen_more_often_is_warned_and_can_be_left_out_of_the_best(
    tmp_path: Path,
) -> None:
    """짝 있는 매핑에서 "해당 없음"이 첫 평가보다 0.10 넘게 오르면 경고한다.
    한도를 켜면 그 평가는 점수가 높아도 최고점으로 고르지 않는다."""
    from transformers import TrainerControl, TrainerState

    def evaluate(limit: float | None) -> dict[str, Any]:
        folder = tmp_path / str(limit)
        best = BestAdapter(folder, 0, 0.0, missed_rise_limit=limit)
        for step, reward, missed in ((1, 0.2, 0.1), (2, 0.5, 0.3)):
            state = TrainerState(global_step=step)
            metrics = {
                "eval_reward": reward,
                "eval_짝 있는 매핑": 0.5,
                "eval_놓친 매핑": 0.5 * missed,
            }
            best.on_evaluate(None, state, TrainerControl(), metrics=metrics, model=_Saver(folder))
        saved: dict[str, Any] = json.loads((folder / "best.json").read_text(encoding="utf-8"))
        return saved

    off = evaluate(None)
    assert off["step"] == 2
    assert [row["missed"] for row in off["history"]] == [0.1, 0.3]
    assert any("해당 없음" in warning for warning in off["warnings"])
    on = evaluate(0.1)
    assert on["step"] == 1
    assert on["history"][1]["excluded"] is True


class _Saver:
    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def save_pretrained(self, path: str | Path) -> None:
        Path(path).mkdir(parents=True, exist_ok=True)
