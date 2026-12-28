"""저장된 응답을 채점하고 모델을 비교한다.

    uv run python -m eval.base_model.grade data/eval/base_model/reasoning-high

정답과 형식이 모두 맞아야 1점이다. 부분 점수는 없고, 원인 문항만 원인과 행을 따로도 센다.
설명 문장은 자동으로 채점하지 않는다.
"""

import argparse
import json
import random
import re
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import mean, median
from typing import Any

from pydantic import ValidationError

from eval.base_model.questions import (
    Answer,
    Cause,
    CauseAnswer,
    Kind,
    Question,
    RowsAnswer,
    VerdictAnswer,
    load_questions,
)
from worker.verifier.finding import Verdict

_FENCE = re.compile(r"\A```(?:json)?\s*\n(.*?)\n?```\Z", re.DOTALL)
_FIELDS = {Kind.MAPPING: ("rows",), Kind.CAUSE: ("cause", "row"), Kind.VERDICT: ("verdict",)}
BOOTSTRAP_ROUNDS = 10_000


@dataclass(frozen=True, slots=True)
class Grade:
    well_formed: bool
    correct: bool = False
    # 표에 없는 행 번호를 냈다.
    invented_row: bool = False
    # 정상인 표를 오류라고 했다.
    false_alarm: bool = False
    # 원인 문항에서만 채운다.
    cause_correct: bool = False
    row_correct: bool = False


def parse(kind: Kind, content: str) -> Answer | None:
    """JSON 객체 하나만 받는다. 코드 블록으로 감싼 것은 허용하고 앞뒤 설명은 허용하지 않는다."""
    text = content.strip()
    if fenced := _FENCE.match(text):
        text = fenced[1]
    try:
        body = json.loads(text)
        fields = {name: body[name] for name in _FIELDS[kind]}
        match kind:
            case Kind.MAPPING:
                return RowsAnswer.model_validate(fields)
            case Kind.CAUSE:
                return CauseAnswer.model_validate(fields)
            case Kind.VERDICT:
                return VerdictAnswer(verdict=Verdict(fields["verdict"]).value)
    except (ValueError, KeyError, TypeError, ValidationError):
        return None


def grade(question: Question, content: str) -> Grade:
    answer = parse(question.kind, content)
    match answer:
        case RowsAnswer(rows=rows):
            return Grade(
                well_formed=True,
                correct=any(
                    isinstance(a, RowsAnswer)
                    and len(rows) == len(a.rows)
                    and set(rows) == set(a.rows)
                    for a in question.accept
                ),
                invented_row=not set(rows) <= set(question.row_ids),
            )
        case CauseAnswer(cause=cause, row=row):
            expected = question.accept[0]
            if not isinstance(expected, CauseAnswer):
                raise TypeError(f"{question.id}: 정답 형식이 문항 종류와 다르다")
            return Grade(
                well_formed=True,
                correct=answer in question.accept,
                invented_row=row is not None and row not in question.row_ids,
                false_alarm=expected.cause is Cause.NONE and cause is not Cause.NONE,
                cause_correct=cause is expected.cause,
                row_correct=row == expected.row,
            )
        case VerdictAnswer(verdict=verdict):
            normal = VerdictAnswer(verdict=Verdict.CONSISTENT.value) in question.accept
            return Grade(
                well_formed=True,
                correct=answer in question.accept,
                false_alarm=normal and verdict in {Verdict.ERROR, Verdict.POSSIBLE},
            )
    return Grade(well_formed=False)


type Scores = Mapping[str, float]


def question_scores(
    questions: Mapping[str, Question], rows: Sequence[Mapping[str, Any]]
) -> dict[str, float]:
    """문항별 정답률. 같은 문항을 여러 번 물은 결과는 서로 독립이 아니라서 먼저 평균한다."""
    scores: dict[str, list[bool]] = defaultdict(list)
    for row in rows:
        scores[row["id"]].append(grade(questions[row["id"]], row["content"]).correct)
    return {key: mean(values) for key, values in scores.items()}


def difference_interval(first: Scores, second: Scores) -> tuple[float, float, float]:
    """같은 문항끼리 짝지은 정답률 차이와 95% 부트스트랩 구간."""
    if first.keys() != second.keys():
        raise ValueError("두 모델이 답한 문항이 다르다")
    gaps = [first[key] - second[key] for key in sorted(first)]
    source = random.Random(0)  # noqa: S311  # 통계용. 다시 돌려도 같은 구간이 나오게 고정한다.
    means = sorted(mean(source.choices(gaps, k=len(gaps))) for _ in range(BOOTSTRAP_ROUNDS))
    low, high = means[int(BOOTSTRAP_ROUNDS * 0.025)], means[int(BOOTSTRAP_ROUNDS * 0.975) - 1]
    return mean(gaps), low, high


def summary(questions: Mapping[str, Question], rows: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    grades = [(questions[row["id"]], grade(questions[row["id"]], row["content"])) for row in rows]
    scores = question_scores(questions, rows)

    def rate(kind: Kind) -> str:
        return f"{mean(s for key, s in scores.items() if questions[key].kind is kind):.1%}"

    causes = [g for q, g in grades if q.kind is Kind.CAUSE]
    usages = [row.get("usage", {}) for row in rows]
    return {
        "응답 수": str(len(rows)),
        "전체 정답률": f"{mean(scores.values()):.1%}",
        **{str(kind): rate(kind) for kind in Kind},
        "원인만 맞음": f"{mean(g.cause_correct for g in causes):.1%}",
        "행만 맞음": f"{mean(g.row_correct for g in causes):.1%}",
        "형식 틀림": str(sum(not g.well_formed for _, g in grades)),
        "없는 행 인용": str(sum(g.invented_row for _, g in grades)),
        "정상을 오류로 봄": str(sum(g.false_alarm for _, g in grades)),
        "출력이 잘림": str(sum(row.get("finish_reason") == "length" for row in rows)),
        "출력 토큰 중앙값": f"{median(u.get('completion_tokens', 0) for u in usages):,.0f}",
        "응답 시간 중앙값(초)": f"{median(row.get('seconds', 0) for row in rows):.1f}",
        "비용(달러)": f"{sum(u.get('cost') or 0 for u in usages):.4f}",
        "제공 업체": ", ".join(sorted({str(row.get("provider")) for row in rows})),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args(argv)
    questions = {question.id: question for question in load_questions()}
    results: dict[str, list[dict[str, Any]]] = {
        path.stem: [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        for path in sorted(args.folder.glob("*.jsonl"))
    }
    if not results or not all(results.values()):
        print(f"오류: {args.folder}에 응답이 없다", file=sys.stderr)
        return 2
    asked = {name: {(row["id"], row["repeat"]) for row in rows} for name, rows in results.items()}
    if any(keys != asked[next(iter(asked))] or len(keys) % 50 for keys in asked.values()):
        print("오류: 모델마다 답한 문항이 다르거나 50문항을 다 채우지 못했다", file=sys.stderr)
        return 2

    summaries = {name: summary(questions, rows) for name, rows in results.items()}
    print(f"| 항목 | {' | '.join(summaries)} |\n|{' --- |' * (len(summaries) + 1)}")
    for item in next(iter(summaries.values())):
        print(f"| {item} | {' | '.join(s[item] for s in summaries.values())} |")

    if len(results) == 2:
        (first, second), scores = results, [question_scores(questions, r) for r in results.values()]
        gap, low, high = difference_interval(*scores)
        print(f"\n정답률 차이({first} - {second}): {gap:+.1%} (95% 구간 {low:+.1%} ~ {high:+.1%})")
        if low <= 0 <= high:
            print("구간에 0이 들어 있어 이 문항으로는 우열을 가릴 수 없다.")
        wrong = [key for key in sorted(questions) if scores[0][key] != scores[1][key]]
        print(f"결과가 갈린 문항: {', '.join(wrong) or '없음'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
