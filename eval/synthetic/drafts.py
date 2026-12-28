"""제출 전 초안에서 생길 법한 상황을 합계 표로 만들고, 코드만으로 어디까지 가리는지 센다.

    uv run python -m eval.synthetic.drafts --sample 회사.json --raw xbrl/ \\
        --exclude 학습에_쓴_회사.json --out data/eval/synthetic/drafts --each 200

| 상황 | 만드는 방법 | 정답 |
|---|---|---|
| 오류 하나 | 목록의 원인 하나를 심는다 | 그 원인과 행 |
| 한 표에 오류 둘 | 서로 다른 원인을 다른 행에 심는다 | 둘 중 어느 것이든 |
| 금액만 고치고 합계는 그대로 둠 | 세부 항목 하나를 1~50% 바꾼다 | 목록에 없음 |

코드가 답을 정할 수 있는지로 거르지 않는다. 그래야 모델에 물을 표의 비율을 셀 수 있다. 실제
초안이 아니라 가정한 상황이라, 이 비율을 실제 초안의 비율로 읽으면 안 된다. 실제 공시의 값이
들어가므로 결과는 커밋하지 않는다.
"""

import argparse
import random
import sys
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from decimal import Decimal
from enum import StrEnum
from functools import partial
from itertools import batched
from pathlib import Path
from typing import Any

from eval.synthetic.filings import shifted
from eval.synthetic.tables import Settled, code_answer, companies, is_truth, read_tables, settled
from training.datasets.build import ERRORS
from training.inject.calculation import inject
from training.problem import Cause, Problem, save_problems
from worker.verifier.error_cause import explanations, with_value
from worker.verifier.table import row_id
from worker.verifier.two_errors import is_supported

_BATCH = 16


class Situation(StrEnum):
    ONE = "오류 하나"
    TWO = "한 표에 오류 둘"
    STALE = "금액만 고치고 합계는 그대로 둠"


def make(
    table: Problem, situation: Situation, cause: Cause, rng: random.Random
) -> tuple[Problem, ...]:
    """표는 같고 정답만 다른 문제들. 정답이 하나면 하나다. 만들지 못하면 비어 있다."""
    if situation is Situation.STALE:
        return _stale(table, rng)
    first = inject(table, cause, rng, lambda _: True)
    if first is None or situation is Situation.ONE:
        return (first,) if first else ()
    for other in rng.sample([c for c in ERRORS if c is not cause], len(ERRORS) - 1):
        second = inject(first, other, rng, lambda p: not {*p.rows} & {*first.rows})
        if second is not None:
            return first.model_copy(update={"lines": second.lines}), second
    return ()


def _stale(table: Problem, rng: random.Random) -> tuple[Problem, ...]:
    choices = [i for i, line in enumerate(table.lines) if i and line.shown]
    for index in rng.sample(choices, len(choices)):
        line = table.lines[index]
        value = shifted(line.shown, Decimal(1).scaleb(-(line.decimals or 0)), rng)
        if value is None:
            continue
        broken = with_value(table, index, value)
        if broken.has_error():
            update = {"cause": Cause.UNLISTED, "row": None, "partner": None, "changed": row_id(0)}
            return (broken.model_copy(update=update),)
    return ()


def situation_of(problem: Problem) -> Situation | None:
    """번호로 안다. 초안 상황으로 만든 문제가 아니면 None."""
    name = problem.id.rpartition("-")[2]
    return next((s for s in Situation if name == _name(s)), None)


def _name(situation: Situation) -> str:
    return f"d{list(Situation).index(situation) + 1}"


def _company(row: Mapping[str, Any], number: int, *, raw: Path) -> list[tuple[Problem, ...]]:
    """상황마다 하나씩. 원인은 회사마다 차례로 돌린다."""
    tables = read_tables(row, raw)
    rng = random.Random(f"draft-{row['corp']}")  # noqa: S311
    found = []
    for situation in Situation:
        for table in rng.sample(tables, len(tables)):
            if made := make(table, situation, ERRORS[number % len(ERRORS)], rng):
                name = f"eval-{row['corp']}-{_name(situation)}"
                found.append(tuple(p.model_copy(update={"id": name}) for p in made))
                break
    return found


def build(rows: Sequence[Mapping[str, Any]], raw: Path, each: int) -> list[Problem]:
    chosen: list[Problem] = []
    counts: Counter[Situation | None] = Counter()
    with ProcessPoolExecutor() as pool:
        for some in batched(enumerate(rows), _BATCH, strict=False):
            numbers, companies_ = zip(*some, strict=True)
            for found in pool.map(partial(_company, raw=raw), companies_, numbers):
                for made in found:
                    situation = situation_of(made[0])
                    if counts[situation] < each:
                        counts[situation] += 1
                        chosen += made
            if all(counts[situation] >= each for situation in Situation):
                break
    return chosen


def describe(problems: Sequence[Problem]) -> str:
    """상황마다 코드가 하나로 좁히는지, 좁힌 답이 맞는지."""
    groups: dict[str, list[list[Problem]]] = defaultdict(list)
    by_id: dict[str, list[Problem]] = defaultdict(list)
    for problem in problems:
        by_id[problem.id].append(problem)
    for truths in by_id.values():
        situation = situation_of(truths[0])
        groups[str(situation)].append(truths)
        if situation is Situation.ONE:
            groups[f"- {truths[0].cause}"].append(truths)
    lines = [
        "| 상황 | 표 | 코드가 하나로 단정 | 그중 맞음 | 하나가 남았지만 단정 안 함 | 그중 맞음 "
        "| 설명이 여럿 | 그중 정답이 남은 설명에 있음 "
        "| 맞는 설명이 없음 | 정답이 하네스 확인을 통과함 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    order = [Situation.ONE, *(f"- {cause}" for cause in ERRORS), Situation.TWO, Situation.STALE]
    for name in order:
        if many := groups.get(name):
            split: dict[Settled, list[list[Problem]]] = defaultdict(list)
            for truths in many:
                split[settled(truths[0])].append(truths)
            code, model = split[Settled.CODE], split[Settled.MODEL]
            unsure = split[Settled.UNSURE]
            right, unsure_right = (
                sum(code_answer(*truths) == 1 for truths in some) for some in (code, unsure)
            )
            within = sum(
                any(is_truth(p, e) for p in truths for e in explanations(p)) for truths in model
            )
            nothing = len(split[Settled.NOTHING])
            # 답을 되돌려 보내는 확인이다. 통과하지 못하면 맞는 답도 "확인 못 함"이 된다.
            passed = sum(any(p.row and is_supported(p, p.cause, p.row) for p in t) for t in many)
            cells = [len(many), len(code), right, len(unsure), unsure_right]
            cells += [len(model), within, nothing, passed]
            lines.append(f"| {name} | {' | '.join(map(str, cells))} |")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--sample", type=Path, required=True, help="회사와 접수번호 목록")
    parser.add_argument("--raw", type=Path, required=True, help="XBRL 압축 파일 폴더")
    parser.add_argument("--exclude", type=Path, action="append", default=[], help="뺄 회사 목록")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--each", type=int, default=100, help="상황마다 만들 표의 수")
    args = parser.parse_args(argv)
    problems = build(companies(args.sample, args.exclude), args.raw, args.each)
    save_problems(args.out / "draft.jsonl", problems)
    note = "실제 초안이 아니라 가정한 상황이다. 비율을 실제 초안의 비율로 읽지 않는다."
    text = f"# 초안 상황의 합계 표\n\n{note}\n\n{describe(problems)}\n"
    (args.out / "draft.md").write_text(text, encoding="utf-8")
    print(text)
    counts = Counter(situation_of(p) for p in {p.id: p for p in problems}.values())
    return int(any(counts[situation] < args.each for situation in Situation))


if __name__ == "__main__":
    sys.exit(main())
