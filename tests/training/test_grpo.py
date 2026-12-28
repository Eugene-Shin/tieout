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
from training.problem import save_problems

pytest.importorskip("trl")

import torch
from peft import PeftModel
from tokenizers import Tokenizer, decoders, models, pre_tokenizers
from transformers import (
    Gemma4Config,
    Gemma4ForConditionalGeneration,
    PreTrainedTokenizerFast,
)
from trl.chat_template_utils import gemma4_v10_chat_template

from training.grpo import RunConfig, load_config, main, read_tokenizer

ROOT = Path(__file__).resolve().parents[2]
SPECIAL = [
    *("<pad>", "<eos>", "<bos>", "<unk>", "<|turn>", "<turn|>", "<|channel>", "<channel|>"),
    *("<|think|>", "<|tool>", "<tool|>", "<|tool_call>", "<tool_call|>", "<|tool_response>"),
    *("<tool_response|>", '<|"|>'),
]


def tiny_tokenizer() -> PreTrainedTokenizerFast:
    """바이트 하나가 토큰 하나인 토크나이저. 특수 토큰과 대화 형식은 Gemma 4와 같다."""
    letters = sorted(pre_tokenizers.ByteLevel.alphabet())
    vocabulary = {token: index for index, token in enumerate([*SPECIAL, *letters])}
    core = Tokenizer(models.BPE(vocab=vocabulary, merges=[]))
    core.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
    core.decoder = decoders.ByteLevel()
    tokenizer = PreTrainedTokenizerFast(
        tokenizer_object=core,
        pad_token="<pad>",  # noqa: S106
        eos_token="<turn|>",  # noqa: S106
        bos_token="<bos>",  # noqa: S106
        unk_token="<unk>",  # noqa: S106
        additional_special_tokens=SPECIAL[4:],
    )
    tokenizer.chat_template = gemma4_v10_chat_template
    return tokenizer


@pytest.fixture(scope="module")
def tiny(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """원본과 구조가 같은 모델(전문가 층, 이미지 모듈 포함)을 저장한다."""
    folder = tmp_path_factory.mktemp("tiny-gemma4")
    tokenizer = tiny_tokenizer()
    torch.manual_seed(0)
    size = len(tokenizer)
    config = Gemma4Config(
        text_config={
            "vocab_size": size,
            "hidden_size": 32,
            "intermediate_size": 32,
            "num_hidden_layers": 2,
            "num_attention_heads": 2,
            "num_key_value_heads": 1,
            "num_global_key_value_heads": 1,
            "head_dim": 16,
            "global_head_dim": 16,
            "hidden_size_per_layer_input": 0,
            "enable_moe_block": True,
            "num_experts": 4,
            "top_k_experts": 2,
            "moe_intermediate_size": 16,
            "layer_types": ["sliding_attention", "full_attention"],
            "pad_token_id": 0,
            "eos_token_id": 5,
            "bos_token_id": 2,
        },
        vision_config={
            "hidden_size": 16,
            "intermediate_size": 16,
            "num_hidden_layers": 1,
            "num_attention_heads": 2,
        },
        image_token_id=size - 1,
        video_token_id=size - 2,
        audio_token_id=size - 3,
    )
    Gemma4ForConditionalGeneration(config).save_pretrained(folder)
    tokenizer.save_pretrained(folder)
    return folder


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
