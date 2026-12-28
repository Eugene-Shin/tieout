"""4비트 26B를 vLLM에 올려 생성 속도, 답 길이, 난이도를 잰다(docs/pilot-training.md).

python -m training.speed answers 결과폴더 [어댑터폴더]   # 속도, 길이, 난이도, 어댑터 적용
python -m training.speed sleep 결과폴더                  # 학습하는 동안 GPU를 비울 수 있는지
"""

import json
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from trl.chat_template_utils import parse_response

from training.grpo import read_tokenizer
from training.problem import Problem, load_problems
from training.rewards.verification import RewardFunction

MODEL = "google/gemma-4-26B-A4B-it"
# 구글이 vLLM용 4비트를 내지 않아 vLLM을 만드는 곳(Red Hat)이 줄인 것을 쓴다.
SMALLER = "RedHatAI/gemma-4-26B-A4B-it-NVFP4"
PROBLEMS = 40
ANSWERS = 4
# 넉넉히 두면 더 짧은 제한에서 몇 개가 잘릴지는 기록으로 계산할 수 있다.
LONGEST = 16384

Generate = Callable[[Sequence[Sequence[int]]], list[list[list[int]]]]


def spread[T](items: Sequence[T], count: int) -> list[T]:
    """고르게 뽑되 회사 안의 순서(정상, 오류)가 한쪽으로 몰리지 않게 한다."""
    return [items[(i * len(items) // count + i % 4) % len(items)] for i in range(count)]


def prompts(problems: Sequence[Problem], tokenizer: Any) -> list[list[int]]:  # noqa: ANN401
    return [
        tokenizer.apply_chat_template(
            p.messages(), add_generation_prompt=True, enable_thinking=True, return_dict=False
        )
        for p in problems
    ]


def measure(
    problems: Sequence[Problem],
    tokenizer: Any,  # noqa: ANN401
    generate: Generate,
    log: Path,
) -> dict[str, float]:
    asked = prompts(problems, tokenizer)
    begin = time.perf_counter()
    answers = generate(asked)
    seconds = time.perf_counter() - begin
    rows = [
        (p, q, ids) for p, q, many in zip(problems, asked, answers, strict=True) for ids in many
    ]
    RewardFunction(log)(
        completions=[[parse_response(tokenizer, ids, prefix=q)] for _, q, ids in rows],
        problem=[p.model_dump_json() for p, _, _ in rows],
        completion_ids=[ids for _, _, ids in rows],
    )
    scored = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    tokens = sum(len(ids) for _, _, ids in rows)
    return {
        "seconds": round(seconds, 1),
        "tokens": tokens,
        "tokens_per_second": round(tokens / seconds, 1),
        "solved": sum(row["solved"] for row in scored[-len(rows) :]),
    }


def _gpu_used_gb() -> float:
    import torch

    free, total = torch.cuda.mem_get_info()
    return float(round((total - free) / 1e9, 1))


def main(argv: Sequence[str]) -> int:
    from vllm import LLM, SamplingParams
    from vllm.lora.request import LoRARequest

    mode, folder = argv[0], Path(argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any] = {}

    def note(**values: object) -> None:
        # 중간에 실패해도 앞에서 잰 값은 남긴다.
        result.update(values)
        text = json.dumps(result, ensure_ascii=False, indent=1)
        (folder / f"{mode}.json").write_text(text, encoding="utf-8")

    tokenizer = read_tokenizer(MODEL)
    # Gemma 4는 말차례가 끝나면 <turn|>을 낸다.
    stops = [tokenizer.eos_token_id, tokenizer.convert_tokens_to_ids("<turn|>")]
    problems = spread(load_problems(Path("data/training/pilot/train.jsonl")), PROBLEMS)
    begin = time.perf_counter()
    llm = LLM(
        model=SMALLER,
        max_model_len=LONGEST + 4096,
        gpu_memory_utilization=0.85 if mode == "answers" else 0.6,
        max_num_seqs=64,
        limit_mm_per_prompt={"image": 0, "audio": 0, "video": 0},
        enable_lora=mode == "answers",
        max_lora_rank=16,
        enable_sleep_mode=mode == "sleep",
        seed=0,
    )
    note(load_seconds=round(time.perf_counter() - begin, 1), used_gb=_gpu_used_gb())

    def ask(asked: Sequence[Sequence[int]], adapter: object = None, **options: Any) -> Any:  # noqa: ANN401
        outputs = llm.generate(
            [{"prompt_token_ids": list(ids)} for ids in asked],
            SamplingParams(stop_token_ids=stops, **options),
            lora_request=adapter,
        )
        return [[list(answer.token_ids) for answer in output.outputs] for output in outputs]

    if mode == "answers":
        log = folder / "rollouts-answers.jsonl"
        log.unlink(missing_ok=True)
        options = {"n": ANSWERS, "temperature": 1.0, "max_tokens": LONGEST}
        note(answers=measure(problems, tokenizer, lambda asked: ask(asked, **options), log))
        if len(argv) > 2 and Path(argv[2]).is_dir():
            try:
                asked = prompts(problems[:8], tokenizer)
                fixed = {"temperature": 0.0, "max_tokens": 256}
                begin = time.perf_counter()
                adapted = ask(asked, LoRARequest("pilot", 1, str(Path(argv[2]).resolve())), **fixed)
                seconds = round(time.perf_counter() - begin, 1)
                changed = sum(a != b for a, b in zip(ask(asked, **fixed), adapted, strict=True))
                note(adapter={"seconds": seconds, "changed": changed, "of": len(asked)})
            except Exception as error:
                # 어댑터가 안 붙어도 속도와 길이는 쓸 수 있다. 이유를 결과에 남긴다.
                note(adapter={"error": repr(error)})
    else:
        asked = prompts(problems[:8], tokenizer)
        fixed = {"temperature": 0.0, "max_tokens": 128}
        before = ask(asked, **fixed)
        for turn in (1, 2):
            begin = time.perf_counter()
            llm.sleep(level=1)
            asleep = time.perf_counter()
            used = _gpu_used_gb()
            llm.wake_up()
            awake = time.perf_counter()
            note(
                **{
                    f"sleep{turn}": {
                        "sleep_seconds": round(asleep - begin, 1),
                        "wake_seconds": round(awake - asleep, 1),
                        "asleep_gb": used,
                        "same_answers": sum(
                            a == b for a, b in zip(before, ask(asked, **fixed), strict=True)
                        ),
                    }
                }
            )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
