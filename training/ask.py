"""서비스가 모델에 보낼 질문을 그대로 vLLM의 4비트 26B에 묻고 답만 남긴다. 채점하지 않는다.

    python -m training.ask 질문.jsonl 결과폴더 [--adapter 폴더] [--max-tokens 16384]

질문 파일은 한 줄에 {"rcept": 접수번호, "key": 질문 키, "messages": [...]}다. 공시를 서비스
코드로 돌려 모은 질문이라, 답을 같은 코드에 다시 넘기면 코드와 AI를 함께 쓴 결과가 나온다.
답은 answers.jsonl에 {"rcept", "key", "reply": {content, finished, model, usage, seconds}}로
적는다. reply는 worker.harness.model.Reply와 같은 모양이다. 학습 전후 모델을 같은 질문으로
견주는 데만 쓰고, 답으로 학습 문제나 규칙을 만들지 않는다.
끊겨도 다시 실행하면 이미 답한 질문은 건너뛴다.
"""

import argparse
import json
import sys
import time
from collections.abc import Mapping, Sequence
from itertools import batched
from pathlib import Path
from typing import Any

from training.durable import append_lines, read_jsonl, write_atomic

# 서비스에서 학습한 모델을 띄울 때의 상한(worker/harness/models.yaml의 local)과 같다.
MAX_TOKENS = 16384
# training/sample.py와 같은 묶음 크기. 질문마다 답은 하나다.
CHUNK = 256


def reply_row(
    question: Mapping[str, Any],
    content: str,
    prompt: int,
    completion: int,
    finished: bool,
    model: str,
) -> dict[str, Any]:
    return {
        "rcept": question["rcept"],
        "key": question["key"],
        "reply": {
            "content": content,
            "finished": finished,
            "model": model,
            "usage": {"prompt_tokens": prompt, "completion_tokens": completion},
            "seconds": 0.0,
        },
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("questions", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--adapter", type=Path)
    parser.add_argument("--max-tokens", type=int, default=MAX_TOKENS)
    parser.add_argument("--memory", type=float, default=0.85, help="vLLM이 쓸 GPU 비율")
    args = parser.parse_args(argv)

    from trl.chat_template_utils import parse_response

    from training.courtesy import DEADLINE_CODE, YIELD_CODE, Courtesy, Pace, too_late
    from training.grpo import PROMPT_ROOM, read_tokenizer, stop_ids
    from training.rollout import adapter_request, start_vllm
    from training.sample import MODEL

    questions = read_jsonl(args.questions)
    args.out.mkdir(parents=True, exist_ok=True)
    answers = args.out / "answers.jsonl"
    done = {row["key"] for row in read_jsonl(answers)}
    waiting = [question for question in questions if question["key"] not in done]
    name = "학습 후" if args.adapter else "4비트 학습 전"
    if waiting:
        tokenizer = read_tokenizer(MODEL)
        stops = stop_ids(tokenizer)
        generate, sleep, wake = start_vllm(
            args.max_tokens + PROMPT_ROOM, args.memory, stops, lora=args.adapter is not None
        )
        wake()
        polite = Courtesy()
        polite.calibrate()
        pace = Pace()
        adapter = adapter_request(args.adapter, 0) if args.adapter else None
        for chunk in batched(waiting, CHUNK, strict=False):
            asked = [
                tokenizer.apply_chat_template(
                    q["messages"],
                    add_generation_prompt=True,
                    enable_thinking=True,
                    return_dict=False,
                )
                for q in chunk
            ]
            outputs = generate(asked, 1, args.max_tokens, adapter)
            lines = []
            for question, prompt, many in zip(chunk, asked, outputs, strict=True):
                completion, _ = many[0]
                message = parse_response(tokenizer, completion, prefix=prompt)
                content = str(message.get("content") or "")
                finished = bool(completion) and completion[-1] in stops
                row = reply_row(question, content, len(prompt), len(completion), finished, name)
                lines.append(json.dumps(row, ensure_ascii=False) + "\n")
            append_lines(answers, lines)
            longest = pace.tick()
            if late := too_late(longest):
                print(f"{late}. 여기까지 저장하고 멈춥니다.", flush=True)
                sleep()
                return DEADLINE_CODE
            if reason := polite.reason():
                print(f"GPU 양보: {reason}. 여기까지 저장하고 멈춥니다.", flush=True)
                sleep()
                return YIELD_CODE
        sleep()
    rows = read_jsonl(answers)
    summary = {
        "questions": len(questions),
        "answers": len(rows),
        "finished": sum(row["reply"]["finished"] for row in rows),
        "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    text = json.dumps(summary, ensure_ascii=False, indent=1)
    write_atomic(args.out / "summary.json", text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
