"""Gemma 4 26B A4B를 48GB GPU 한 장에 싣기 위해 전문가 층만 4비트로 줄인다.

파라미터의 약 90%가 전문가 층인데 nn.Linear가 아닌 3차원 가중치라 transformers의 4비트 옵션이
건드리지 않는다. 그래서 직접 줄여 두고, 층을 계산할 때만 원래 크기로 풀었다가 버린다.
전문가 층은 학습하지 않으므로 어댑터는 줄이지 않은 원본에도 그대로 붙는다.
"""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from accelerate import init_empty_weights
from accelerate.utils import set_module_tensor_to_device
from bitsandbytes.functional import dequantize_4bit, quantize_4bit
from huggingface_hub import snapshot_download
from safetensors import safe_open
from transformers import AutoConfig, Gemma4ForConditionalGeneration, GenerationConfig
from transformers.models.gemma4.modeling_gemma4 import Gemma4TextExperts

_WEIGHTS = ("gate_up_proj", "down_proj")


class QuantizedExperts(Gemma4TextExperts):  # type: ignore[misc]
    """가중치를 4비트(nf4)로 들고 있는 전문가 층."""

    def __init__(self, config: Any) -> None:  # noqa: ANN401
        with init_empty_weights():
            super().__init__(config)
        for name in _WEIGHTS:
            delattr(self, name)
        self._packed: dict[str, tuple[Any, Any]] = {}

    def store(self, name: str, value: Any) -> None:  # noqa: ANN401
        self._packed[name] = quantize_4bit(value, quant_type="nf4")

    def stored_bytes(self) -> int:
        tensors = [t for packed, state in self._packed.values() for t in (packed, state.absmax)]
        return sum(t.numel() * t.element_size() for t in tensors)

    def forward(self, *args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
        try:
            for name, (packed, state) in self._packed.items():
                setattr(self, name, dequantize_4bit(packed, state))
            return super().forward(*args, **kwargs)
        finally:
            # 붙들고 있으면 모든 층이 풀린 채로 쌓인다.
            for name in _WEIGHTS:
                self.__dict__.pop(name, None)


def _tensors(folder: Path) -> Iterator[tuple[str, Any]]:
    index = folder / "model.safetensors.index.json"
    files = (
        sorted(set(json.loads(index.read_text(encoding="utf-8"))["weight_map"].values()))
        if index.is_file()
        else ["model.safetensors"]
    )
    for file in files:
        with safe_open(folder / file, framework="pt") as weights:
            for name in weights.keys():  # noqa: SIM118
                yield name, weights.get_tensor(name)


def load_quantized(name: str, dtype: Any, device: Any) -> Any:  # noqa: ANN401
    """가중치를 하나씩 GPU로 옮긴다. 모델 전체를 메모리(RAM)에 올리지 않는다."""
    folder = Path(name)
    if not folder.is_dir():
        folder = Path(snapshot_download(name, allow_patterns=["*.json", "*.safetensors"]))
    config = AutoConfig.from_pretrained(folder)
    with init_empty_weights(include_buffers=False):
        model = Gemma4ForConditionalGeneration._from_config(config, dtype=dtype)

    experts: dict[str, QuantizedExperts] = {}
    for path, module in list(model.named_modules()):
        if isinstance(module, Gemma4TextExperts):
            experts[path] = QuantizedExperts(module.config)
            model.set_submodule(path, experts[path])

    waiting = set(model.state_dict()) | {f"{path}.{w}" for path in experts for w in _WEIGHTS}
    waiting -= set(model.all_tied_weights_keys)
    unknown = []
    for key, value in _tensors(folder):
        if key not in waiting:
            unknown.append(key)
            continue
        waiting.remove(key)
        path, _, weight = key.rpartition(".")
        if path in experts:
            experts[path].store(weight, value.to(device, dtype))
        else:
            set_module_tensor_to_device(model, key, device, value=value, dtype=dtype)
    if waiting or unknown:
        raise ValueError(f"가중치 이름이 맞지 않는다. 없음: {sorted(waiting)}, 남음: {unknown}")
    model.tie_weights()
    model.to(device)
    model.config._name_or_path = name
    if (folder / "generation_config.json").is_file():
        model.generation_config = GenerationConfig.from_pretrained(folder)
    return model


def move(model: Any, device: str) -> None:  # noqa: ANN401
    """학습 모델을 통째로 옮긴다. 4비트 전문가 층은 사전에 들고 있어 .to()가 옮기지 않는다.

    매개변수 객체는 그대로 두고 값만 옮기므로 옵티마이저 상태가 가리키는 대상은 바뀌지 않는다.
    """
    model.to(device)
    for module in model.modules():
        if isinstance(module, QuantizedExperts):
            for name, (packed, state) in module._packed.items():
                state.to(device)
                module._packed[name] = (packed.to(device), state)
