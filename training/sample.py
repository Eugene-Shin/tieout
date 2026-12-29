"""vLLM에 올린 4비트 26B로 문제마다 답을 여러 개 만들고 채점한다.

    python -m training.sample 문제.jsonl 결과폴더 [--answers 8] [--max-tokens 16384]
        [--adapter 폴더] [--role 항목 매핑]

한 번 돌린 결과로 세 가지를 얻는다(docs/main-training.md).
- 난이도: 문제마다 몇 번 맞혔는지. 모두 맞히거나 모두 틀린 문제는 GRPO 신호가 없다.
- 답 길이: 얼마로 잘라야 답이 잘리지 않는지.
- 풀이 예시: 코드가 정답으로 확인한 답. training/sft.py가 고른다.
어댑터를 주면 학습한 모델을 처음 보는 회사의 문제로 평가하는 데 쓴다.
끊겨도 다시 실행하면 이미 푼 문제는 건너뛴다.
"""

import argparse
import json
import sys
import time
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from itertools import batched
from pathlib import Path
from statistics import mean
from typing import Any

from training.roles import Role, Task, grade, is_example, load_tasks

MODEL = "google/gemma-4-26B-A4B-it"
# 한 번에 보내는 문제 수. 끊겼을 때 잃는 양과 vLLM이 한꺼번에 처리하는 양 사이의 타협이다.
CHUNK = 32
# 잘림 비율을 계산해 둘 길이. 본 학습의 답 길이 상한은 이 중에서 고른다.
LIMITS = (4096, 6144, 8192, 12288, 16384)


def record(
    task: Task, k: int, content: str, completion: Sequence[int], finished: bool
) -> dict[str, Any]:
    """보상은 역할의 최고점으로 나눈 값이다(training/roles.py)."""
    graded = grade(task.role, task.problem, content)
    return graded.record | {
        "id": task.id,
        "role": str(task.role),
        "k": k,
        "reward": graded.reward,
        "solved": graded.solved,
        "finished": finished,
        "tokens": len(completion),
        "content": content,
        "completion_ids": list(completion),
    }


def summarize(tasks: Sequence[Task], rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    ids = {task.id for task in tasks}
    rows = [row for row in rows if row["id"] in ids]
    if not rows:
        return {"answers": 0}
    lengths = sorted(row["tokens"] for row in rows)
    per_problem: dict[str, list[bool]] = defaultdict(list)
    per_group: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        per_problem[row["id"]].append(row["solved"])
        # 시험 학습(옛 코드)의 기록에는 group이 없고 true_cause만 있다.
        per_group[row.get("group") or row["true_cause"]].append(row)
    counts = [sum(results) for results in per_problem.values()]
    done = sorted(row["tokens"] for row in rows if row["finished"]) or [0]
    return {
        "problems": len(per_problem),
        "answers": len(rows),
        "solved": round(mean(row["solved"] for row in rows), 3),
        "mean_reward": round(mean(row["reward"] for row in rows), 3),
        "well_formed": round(mean(row["well_formed"] for row in rows), 3),
        "false_alarm": round(mean(row.get("false_alarm", False) for row in rows), 3),
        "finished": round(mean(row["finished"] for row in rows), 3),
        "tokens": {
            "mean": round(mean(lengths)),
            **{f"p{q}": lengths[min(len(lengths) - 1, len(lengths) * q // 100)] for q in (50, 90)},
            "max": lengths[-1],
        },
        # 끝까지 쓴 답의 길이. 본 학습의 답 길이 상한은 이 최댓값으로 정한다.
        "finished_tokens": {
            "p99": done[min(len(done) - 1, len(done) * 99 // 100)],
            "max": done[-1],
        },
        # 이 길이에서 잘렸을 답의 비율. 상한에서 끝나지 못한 답은 모든 길이에서 잘린다.
        "cut_at": {
            str(limit): round(
                mean(row["tokens"] >= limit or not row["finished"] for row in rows), 3
            )
            for limit in LIMITS
        },
        # 유형(원인, 매핑 종류)별 정답률과 끝까지 쓴 비율. 끝난 답이 적은 유형은 풀이 예시가
        # 모자라므로 더 긴 길이로 다시 푼다(docs/main-training.md).
        "solved_by_group": {
            group: round(mean(row["solved"] for row in group_rows), 3)
            for group, group_rows in sorted(per_group.items())
        },
        "finished_by_group": {
            group: round(mean(row["finished"] for row in group_rows), 3)
            for group, group_rows in sorted(per_group.items())
        },
        "examples_by_group": {
            group: len({row["id"] for row in group_rows if is_example(row)})
            for group, group_rows in sorted(per_group.items())
        },
        # 문제마다 맞힌 답의 수별 문제 수. 0과 응답 수 양 끝은 GRPO 신호가 없다.
        "solved_count": {str(n): counts.count(n) for n in sorted(set(counts))},
        "examples": sum(is_example(row) for row in rows),
        "problems_with_example": len({row["id"] for row in rows if is_example(row)}),
    }


def read_rows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("problems", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--answers", type=int, default=8)
    parser.add_argument("--max-tokens", type=int, default=16384)
    parser.add_argument("--start", type=int, default=0, help="앞의 이만큼은 건너뛴다")
    parser.add_argument("--limit", type=int, help="이만큼만 푼다")
    parser.add_argument("--adapter", type=Path)
    parser.add_argument("--memory", type=float, default=0.85, help="vLLM이 쓸 GPU 비율")
    parser.add_argument("--role", type=Role, default=Role.CAUSE, help="문제 파일의 역할")
    args = parser.parse_args(argv)

    from trl.chat_template_utils import parse_response

    from training.grpo import PROMPT_ROOM, read_tokenizer, stop_ids
    from training.rollout import adapter_request, start_vllm

    end = None if args.limit is None else args.start + args.limit
    problems = load_tasks(args.role, args.problems)[args.start : end]
    args.out.mkdir(parents=True, exist_ok=True)
    answers = args.out / "answers.jsonl"
    done = {row["id"] for row in read_rows(answers)}
    waiting = [problem for problem in problems if problem.id not in done]
    tokenizer = read_tokenizer(MODEL)
    stops = stop_ids(tokenizer)
    timing = args.out / "timing.json"
    seconds = json.loads(timing.read_text()) if timing.is_file() else {"generate": 0.0}
    if waiting:
        begin = time.perf_counter()
        generate, sleep, wake = start_vllm(
            args.max_tokens + PROMPT_ROOM, args.memory, stops, lora=args.adapter is not None
        )
        wake()
        seconds["load"] = round(time.perf_counter() - begin, 1)
        adapter = adapter_request(args.adapter, 0) if args.adapter else None
        for chunk in batched(waiting, CHUNK, strict=False):
            asked = [
                tokenizer.apply_chat_template(
                    p.messages,
                    add_generation_prompt=True,
                    enable_thinking=True,
                    return_dict=False,
                )
                for p in chunk
            ]
            begin = time.perf_counter()
            outputs = generate(asked, args.answers, args.max_tokens, adapter)
            seconds["generate"] += time.perf_counter() - begin
            lines = []
            for problem, prompt, many in zip(chunk, asked, outputs, strict=True):
                for k, (completion, _) in enumerate(many):
                    message = parse_response(tokenizer, completion, prefix=prompt)
                    content = str(message.get("content") or "")
                    finished = bool(completion) and completion[-1] in stops
                    row = record(problem, k, content, completion, finished)
                    lines.append(json.dumps(row, ensure_ascii=False) + "\n")
            with answers.open("a", encoding="utf-8") as file:
                file.writelines(lines)
            timing.write_text(json.dumps(seconds), encoding="utf-8")
        # 프로세스 방식이면 vLLM 프로세스를 끝내 GPU를 비운다.
        sleep()
    summary = summarize(problems, read_rows(answers))
    generated = sum(row["tokens"] for row in read_rows(answers))
    if seconds["generate"]:
        summary["tokens_per_second"] = round(generated / seconds["generate"], 1)
    summary["seconds"] = {key: round(value, 1) for key, value in seconds.items()}
    text = json.dumps(summary, ensure_ascii=False, indent=1)
    (args.out / "summary.json").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
