"""합계 표 평가 문제에서 코드만으로 푼 점수와 모델의 점수를 나란히 놓는다.

    uv run python -m eval.synthetic.grade unclear.jsonl \\
        --answers "학습 전=base/answers.jsonl" --answers "학습 후=tuned/answers.jsonl"

답 파일은 training.sample이 만드는 것처럼 줄마다 id와 content가 있으면 된다. 오류 유무, 행, 원인을
모두 맞혀야 맞은 것으로 센다. 같은 문제에 답이 여럿이면 문제마다 먼저 평균한다.
"""

import argparse
import json
import sys
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import mean, median
from typing import Any

from eval.base_model.grade import difference_interval
from eval.intervals import rate
from eval.synthetic.drafts import Situation, situation_of
from eval.synthetic.tables import code_answer
from training.problem import Cause, Problem, load_problems
from training.rewards.verification import Score, score

type Rows = Sequence[Mapping[str, Any]]
type Scores = dict[str, float]
type Graded = Sequence[tuple[Mapping[str, Any], _Graded]]


def table(problems: Sequence[Problem], answers: Mapping[str, Rows]) -> str:
    answered = [{row["id"] for row in rows} for rows in answers.values()]
    used = [p for p in problems if all(p.id in ids for ids in answered)]
    if not used:
        return "모든 모델이 답한 문제가 없다."
    # 번호가 같은 문제는 표가 같고 정답만 다르다. 어느 것을 맞혀도 된다.
    truths: dict[str, list[Problem]] = defaultdict(list)
    for problem in used:
        truths[problem.id].append(problem)
    by_id = {key: many[0] for key, many in truths.items()}
    graded = {
        name: [
            (row, _best(truths[row["id"]], row["content"])) for row in rows if row["id"] in by_id
        ]
        for name, rows in answers.items()
    }
    code = {key: code_answer(*many) for key, many in truths.items()}
    models = {name: _per_problem(rows) for name, rows in graded.items()}
    parts = [_by_cause(list(by_id.values()), code, models)]
    if len(by_id) < (total := len({problem.id for problem in problems})):
        parts.append(f"모든 모델이 답한 문제만 셌다({total}개 중 {len(by_id)}개).")
    if models:
        parts += [_details(by_id, graded), _gaps(code, models)]
    return "\n\n".join(parts) + "\n"


@dataclass(frozen=True)
class _Graded:
    score: Score
    right: bool


def _best(truths: Sequence[Problem], content: str) -> _Graded:
    graded = [
        _Graded(result, _is_right(problem, result))
        for problem in truths
        for result in (score(problem, content),)
    ]
    return max(graded, key=lambda g: (g.right, g.score.located, g.score.cause))


def _is_right(problem: Problem, result: Score) -> bool:
    # 오류가 둘인 표에서는 맞는 원인도 코드 확인을 통과하지 못해, 보상과 달리 정답과만 견준다.
    # 목록에 없는 원인은 짚을 행이 없다.
    placed = result.located or problem.cause in (Cause.NONE, Cause.UNLISTED)
    return result.detected and placed and result.cause


def _per_problem(rows: Graded) -> Scores:
    results: dict[str, list[bool]] = defaultdict(list)
    for row, graded in rows:
        results[row["id"]].append(graded.right)
    return {key: mean(values) for key, values in results.items()}


def _by_cause(problems: Sequence[Problem], code: Scores, models: Mapping[str, Scores]) -> str:
    names = ["유형", "문제", "코드만", *models]
    lines = [f"| {' | '.join(names)} |", f"|---|---:|---:|{'---|' * len(models)}"]
    # 초안 상황은 정답이 여럿일 수 있어 원인 대신 상황으로 나눈다.
    kinds = {p.id: situation_of(p) or p.cause for p in problems}
    groups = [
        (str(kind), [key for key, own in kinds.items() if own is kind])
        for kind in (*Cause, *Situation)
    ]
    for name, ids in [*groups, ("모두", [p.id for p in problems])]:
        if ids:
            cells = [_share([scores[key] for key in ids]) for scores in models.values()]
            baseline = f"{mean(code[key] for key in ids):.0%}"
            lines.append(f"| {' | '.join([name, str(len(ids)), baseline, *cells])} |")
    return "\n".join(lines)


def _share(values: Sequence[float]) -> str:
    if all(value in (0, 1) for value in values):
        return rate(round(sum(values)), len(values))
    # 문제마다 여러 번 답해 평균이 섞이면 맞은 수로 구간을 낼 수 없다.
    return f"{mean(values):.0%}"


def _details(
    problems: Mapping[str, Problem],
    graded: Mapping[str, Graded],
) -> str:
    lines = [f"| 항목 | {' | '.join(graded)} |", f"|---|{'---:|' * len(graded)}"]

    def add(name: str, show: Callable[[Graded], str]) -> None:
        lines.append(f"| {name} | {' | '.join(show(rows) for rows in graded.values())} |")

    def share(judge: Callable[[Score], bool], wrong: bool | None = None) -> Callable[[Graded], str]:
        def show(rows: Graded) -> str:
            chosen = [
                judge(graded.score)
                for row, graded in rows
                if wrong is None or problems[row["id"]].has_error() is wrong
            ]
            return f"{mean(chosen):.0%}" if chosen else "-"

        return show

    add("행만 맞음", share(lambda s: s.located, wrong=True))
    add("원인만 맞음", share(lambda s: s.cause, wrong=True))
    add("정상을 오류로 봄", share(lambda s: s.false_alarm, wrong=False))
    add("형식 틀림", share(lambda s: not s.well_formed))
    add("없는 행 인용", share(lambda s: s.invented_row))
    add("답 토큰 중앙값", lambda rows: _middle([_tokens(row) for row, _ in rows], ",.0f"))
    add("답 시간 중앙값(초)", lambda rows: _middle([row.get("seconds") for row, _ in rows], ".1f"))
    costs = {name: [_usage(row, "cost") for row, _ in rows] for name, rows in graded.items()}
    cells = [f"{mean(known):.4f}" if (known := _known(c)) else "-" for c in costs.values()]
    lines.append(f"| 답 1개 비용(달러) | {' | '.join(cells)} |")
    return "\n".join(lines)


def _tokens(row: Mapping[str, Any]) -> float | None:
    tokens: float | None = row.get("tokens")
    return tokens if tokens is not None else _usage(row, "completion_tokens")


def _usage(row: Mapping[str, Any], key: str) -> float | None:
    value: float | None = (row.get("usage") or {}).get(key)
    return value


def _known(values: Sequence[float | None]) -> list[float]:
    return [value for value in values if value is not None]


def _middle(values: Sequence[float | None], form: str) -> str:
    known = _known(values)
    return format(median(known), form) if known else "-"


def _gaps(code: Scores, models: Mapping[str, Scores]) -> str:
    """같은 문제끼리 짝지은 차이. 구간에 0이 들어 있으면 우열을 가릴 수 없다."""
    names = ["코드만", *models]
    scores = [code, *models.values()]
    lines = []
    for later in range(1, len(names)):
        for first in range(later):
            gap, low, high = (100 * v for v in difference_interval(scores[later], scores[first]))
            unsure = " 우열을 가릴 수 없음" if low <= 0 <= high else ""
            lines.append(
                f"- {names[later]} - {names[first]}: {gap:+.0f}%p "
                f"(95% 구간 {low:+.0f} ~ {high:+.0f}%p){unsure}"
            )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("problems", type=Path)
    parser.add_argument("--answers", action="append", default=[], help="이름=답 파일")
    parser.add_argument("--out", type=Path, help="보고서를 저장할 파일")
    args = parser.parse_args(argv)
    answers = {}
    for item in args.answers:
        name, _, path = item.partition("=")
        lines = Path(path).read_text(encoding="utf-8").splitlines()
        answers[name] = [json.loads(line) for line in lines if line]
    text = table(load_problems(args.problems), answers)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
