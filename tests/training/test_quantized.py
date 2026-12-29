"""전문가 층을 4비트로 줄인 모델이 원래 모델과 같은 일을 하는지 작은 모델로 확인한다."""

import json
from pathlib import Path

import pytest

pytest.importorskip("trl")
pytest.importorskip("bitsandbytes")

import torch
from peft import LoraConfig, get_peft_model
from safetensors.torch import load_file, save_file
from transformers import Gemma4ForConditionalGeneration

from training.quantized import load_quantized

TARGETS = r".*language_model\..*\.(q_proj|v_proj|up_proj)"
CPU = torch.device("cpu")


def sharpen(folder: Path, target: Path) -> Path:
    """4비트로 표현되는 값(-1, 0, 1)만 남겨, 압축해도 값이 달라지지 않는 모델을 만든다."""
    target.mkdir()
    for file in folder.iterdir():
        if file.suffix != ".safetensors":
            (target / file.name).write_bytes(file.read_bytes())
    tensors = load_file(folder / "model.safetensors")
    for name, value in tensors.items():
        if ".experts." in name:
            # 묶음마다 최댓값이 1이 되도록 첫 값을 1로 둔다.
            signs = torch.sign(value).flatten()
            signs[::32] = 1
            tensors[name] = signs.view_as(value) * 1.0
    names = sorted(tensors)
    parts = {"a.safetensors": names[::2], "b.safetensors": names[1::2]}
    for part, members in parts.items():
        save_file({n: tensors[n].contiguous() for n in members}, target / part)
    index = {"metadata": {}, "weight_map": {n: part for part, ns in parts.items() for n in ns}}
    (target / "model.safetensors.index.json").write_text(json.dumps(index), encoding="utf-8")
    return target


@pytest.fixture
def ids() -> torch.Tensor:
    return torch.arange(20, 60).view(2, 20)


@pytest.mark.parametrize("dtype", [torch.float32, torch.bfloat16])
def test_the_answer_is_the_same_when_no_precision_is_lost(
    tiny: Path, tmp_path: Path, ids: torch.Tensor, dtype: torch.dtype
) -> None:
    folder = sharpen(tiny, tmp_path / "sharp")
    original = Gemma4ForConditionalGeneration.from_pretrained(folder, dtype=dtype).eval()
    small = load_quantized(str(folder), dtype, CPU).eval()
    with torch.no_grad():
        torch.testing.assert_close(small(input_ids=ids).logits, original(input_ids=ids).logits)


def test_expert_weights_take_about_an_eighth_of_float32(tiny: Path) -> None:
    model = load_quantized(str(tiny), torch.float32, CPU)
    assert not [name for name, _ in model.named_parameters() if ".experts." in name]
    experts = [m for m in model.modules() if type(m).__name__ == "QuantizedExperts"]
    assert len(experts) == 2
    # 가중치 하나에 반 바이트, 64개마다 배율 4바이트.
    weights = 4 * (2 * 16 * 32 + 32 * 16)
    assert experts[0].stored_bytes() == weights // 2 + weights // 64 * 4


def test_gradients_match_and_reach_only_the_adapter(
    tiny: Path, tmp_path: Path, ids: torch.Tensor
) -> None:
    folder = sharpen(tiny, tmp_path / "sharp")
    gradients = []
    for quantized in (False, True):
        base = (
            load_quantized(str(folder), torch.float32, CPU)
            if quantized
            else Gemma4ForConditionalGeneration.from_pretrained(folder, dtype=torch.float32)
        )
        torch.manual_seed(1)
        model = get_peft_model(base, LoraConfig(r=2, target_modules=TARGETS))
        model.enable_input_require_grads()
        model.gradient_checkpointing_enable()
        model.train()
        model(input_ids=ids, labels=ids).loss.backward()
        gradients.append({n: p.grad for n, p in model.named_parameters() if p.grad is not None})
    original, small = gradients
    assert original
    assert set(small) == set(original)
    assert all("lora_" in name for name in small)
    for name, value in original.items():
        torch.testing.assert_close(small[name], value, msg=name)


def test_a_missing_weight_is_an_error(tiny: Path, tmp_path: Path) -> None:
    folder = sharpen(tiny, tmp_path / "sharp")
    index = json.loads((folder / "model.safetensors.index.json").read_text(encoding="utf-8"))
    lost = load_file(folder / "a.safetensors")
    name = next(n for n in lost if n.endswith("experts.down_proj"))
    del lost[name], index["weight_map"][name]
    save_file(lost, folder / "a.safetensors")
    (folder / "model.safetensors.index.json").write_text(json.dumps(index), encoding="utf-8")
    with pytest.raises(ValueError, match=name):
        load_quantized(str(folder), torch.float32, CPU)


def test_moving_the_model_also_moves_the_packed_experts(tiny: Path, ids: torch.Tensor) -> None:
    """생성하는 동안 학습 모델을 일반 메모리로 내렸다 올린다. 4비트 전문가 층도 함께 옮긴다."""
    from training.quantized import move

    model = load_quantized(str(tiny), torch.float32, CPU).eval()
    with torch.no_grad():
        before = model(input_ids=ids).logits
    moved: list[str] = []
    experts = [m for m in model.modules() if type(m).__name__ == "QuantizedExperts"]
    for expert in experts:
        for name, (packed, state) in list(expert._packed.items()):
            original = state.to

            def record(device: str, original: object = original) -> None:
                moved.append(device)
                original(device)  # type: ignore[operator]

            state.to = record
            expert._packed[name] = (packed, state)
    move(model, "cpu")
    assert moved == ["cpu"] * 4
    with torch.no_grad():
        torch.testing.assert_close(model(input_ids=ids).logits, before)
