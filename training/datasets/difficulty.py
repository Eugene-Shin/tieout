"""난이도 필터. 여러 번 풀어 모두 맞거나 모두 틀린 문제는 학습 신호가 없어 뺀다.

uv run python -m training.datasets.difficulty train.jsonl rollouts.jsonl train-filtered.jsonl
"""

import argparse
import json
import sys
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from training.problem import Problem, load_problems, save_problems

ROLLOUTS = 8


def keep_learnable(
    problems: Iterable[Problem], rollouts: Iterable[Mapping[str, Any]]
) -> list[Problem]:
    results: dict[str, list[bool]] = defaultdict(list)
    for row in rollouts:
        results[row["id"]].append(row["solved"])
    kept = []
    for problem in problems:
        solved = results[problem.id]
        if len(solved) < ROLLOUTS:
            raise ValueError(f"{problem.id}: 응답이 {len(solved)}개다. {ROLLOUTS}개가 필요하다")
        if 0 < sum(solved) < len(solved):
            kept.append(problem)
    return kept


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("problems", type=Path)
    parser.add_argument("rollouts", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(argv)
    problems = load_problems(args.problems)
    rollouts = [json.loads(line) for line in args.rollouts.read_text("utf-8").splitlines()]
    kept = keep_learnable(problems, rollouts)
    save_problems(args.output, kept)
    print(f"{len(problems)}개 중 {len(kept)}개를 남겼다")
    return 0


if __name__ == "__main__":
    sys.exit(main())
