"""학습 시험이 함께 쓰는 아주 작은 Gemma 4."""

from pathlib import Path
from typing import Any

import pytest

SPECIAL = [
    *("<pad>", "<eos>", "<bos>", "<unk>", "<|turn>", "<turn|>", "<|channel>", "<channel|>"),
    *("<|think|>", "<|tool>", "<tool|>", "<|tool_call>", "<tool_call|>", "<|tool_response>"),
    *("<tool_response|>", '<|"|>'),
]


def tiny_tokenizer() -> Any:  # noqa: ANN401
    """바이트 하나가 토큰 하나인 토크나이저. 특수 토큰과 대화 형식은 Gemma 4와 같다."""
    from tokenizers import Tokenizer, decoders, models, pre_tokenizers
    from transformers import PreTrainedTokenizerFast
    from trl.chat_template_utils import gemma4_v10_chat_template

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


@pytest.fixture(scope="session")
def tiny(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """원본과 구조가 같은 모델(전문가 층, 이미지 모듈 포함)을 저장한다."""
    import torch
    from transformers import Gemma4Config, Gemma4ForConditionalGeneration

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
