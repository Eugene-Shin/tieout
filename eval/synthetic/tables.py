"""합계 표에 오류를 심어 유형마다 같은 수의 평가 문제를 만든다.

    uv run python -m eval.synthetic.tables --sample 회사.json --raw xbrl/ \\
        --exclude 학습에_쓴_회사.json --out data/eval/synthetic/tables --each 100

- clear.jsonl: 코드가 표에서 답을 하나로 정할 수 있는 문제. 유형마다 100개와 정상 100개다.
  학습 문제와 같은 종류라 코드만으로 다 맞힌다. 모델이 학습한 것을 새 회사에서도 하는지 본다.
- unclear.jsonl: 표와 모순되지 않는 설명이 여럿이거나 흔적이 다른 설명을 가리키는 문제.
  목록에 없는 원인인데 다른 설명이 우연히 맞는 문제도 여기에 둔다. 모델이 코드보다
  나은지는 여기서만 알 수 있다.

실제 공시의 값이 들어가므로 결과는 커밋하지 않는다.
"""

import argparse
import json
import random
import sys
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from enum import StrEnum
from functools import partial
from itertools import batched
from pathlib import Path
from typing import Any, Self

from training.datasets.build import COMPARISON_CORPS, ERRORS, clean_tables
from training.inject.calculation import inject, is_decidable, round_total
from training.problem import Cause, Problem, save_problems
from worker.parsing.xbrl import XbrlFormatError, load_report
from worker.verifier.error_cause import Explanation, explanations
from worker.verifier.table import SumTable
from worker.verifier.two_errors import has_partners, rules_out_a_stale_total

# 회사 하나에서 고를 오류 문제 수. 많이 고르면 몇 회사의 표가 결과를 좌우한다.
_PER_COMPANY = 4
# 원인 하나에 살펴볼 표의 수.
_MAX_TABLES = 4
# 이만큼 만들 때마다 모자란 유형을 다시 센다.
_BATCH = 4
# 코드가 하나로 좁히지 못하는 원인. 목록에 없음은 늘 다른 설명이 우연히 맞는 표다.
_UNCLEAR = (*ERRORS, Cause.UNLISTED)


def code_choices(table: SumTable) -> list[Explanation]:
    """코드가 표에서 고른 설명. 전기나 다른 재무제표에 흔적이 있는 것을 먼저 믿는다."""
    found = explanations(table)
    return [e for e in found if e.traced] or found


class Settled(StrEnum):
    """표의 원인을 누가 정하는지."""

    CODE = "코드가 표에서 하나로 좁힘"
    UNSURE = "하나가 남았지만 합계를 그대로 뒀을 수도 있음"
    MODEL = "설명이 여럿이라 모델에 물음"
    NOTHING = "표의 값으로 설명되는 원인이 없음"


def settled(table: SumTable) -> Settled:
    chosen = code_choices(table)
    if not chosen:
        # 하나만 고쳐서는 맞지 않아도 둘을 함께 고쳐 맞으면 모델에 묻는다.
        return Settled.MODEL if has_partners(table) else Settled.NOTHING
    if len(chosen) > 1:
        return Settled.MODEL
    if rules_out_a_stale_total(table, chosen[0].cause):
        return Settled.CODE
    return Settled.UNSURE


def code_answer(*truths: Problem) -> float:
    """코드만으로 원인과 행을 맞힐 확률. 설명이 여럿 남으면 그중 하나를 무작위로 고른다.

    정답이 여럿인 표는 표가 같고 정답만 다른 문제들로 받는다.
    """
    problem = truths[0]
    if not problem.has_error():
        return float(problem.cause is Cause.NONE)
    chosen = code_choices(problem)
    if not chosen:
        return float(problem.cause is Cause.UNLISTED)
    return sum(any(is_truth(p, e) for p in truths) for e in chosen) / len(chosen)


def needs_judgement(problem: Problem) -> bool:
    """정답이 표와 모순되지 않지만 코드가 그것 하나로 좁히지 못한다."""
    if problem.cause is Cause.UNLISTED:
        return is_decidable(problem)
    return not is_decidable(problem) and any(is_truth(problem, e) for e in explanations(problem))


def is_truth(problem: Problem, explanation: Explanation) -> bool:
    rows = frozenset(problem.row_ids.index(row) for row in problem.rows)
    return explanation.cause is problem.cause and explanation.rows == rows


@dataclass(frozen=True)
class _Company:
    corp: str
    rcept: str
    normal: Problem | None = None
    clear: tuple[Problem, ...] = ()
    unclear: tuple[Problem, ...] = ()


@dataclass(frozen=True)
class _Wanted:
    """아직 모자란 유형. 모자란 순서다."""

    normal: bool
    clear: tuple[Cause, ...]
    unclear: tuple[Cause, ...]

    def turned(self, steps: int) -> Self:
        def turn(causes: tuple[Cause, ...]) -> tuple[Cause, ...]:
            start = steps % len(causes) if causes else 0
            return causes[start:] + causes[:start]

        return replace(self, clear=turn(self.clear), unclear=turn(self.unclear))


def read_tables(row: Mapping[str, Any], raw: Path) -> Sequence[Problem]:
    """맞는 합계 표만. 파일이 없거나 읽지 못하면 없다."""
    path = raw / f"{row['rcept']}_11011.zip"
    if not path.is_file():
        return []
    try:
        return clean_tables(load_report(path), row["corp"], row["rcept"])
    except XbrlFormatError as error:
        print(f"건너뜀 {row['rcept']}: {error}", file=sys.stderr)
        return []


def _company(row: Mapping[str, Any], wanted: _Wanted, *, raw: Path) -> _Company:
    corp, rcept = row["corp"], row["rcept"]
    tables = read_tables(row, raw)
    if not tables:
        return _Company(corp, rcept)
    rng = random.Random(f"eval-{corp}")  # noqa: S311
    normal = rng.choice(tables) if wanted.normal else None
    # 정상 문제의 절반은 반올림 차이가 있게 만든다. 학습 문제와 같은 방식이다.
    if normal and rng.random() < 0.5:
        normal = round_total(normal) or normal
    return _Company(
        corp,
        rcept,
        normal,
        _inject_some(tables, rng, wanted.clear, is_decidable),
        _inject_some(tables, rng, wanted.unclear, needs_judgement),
    )


def _inject_some(
    tables: Sequence[Problem],
    rng: random.Random,
    causes: Sequence[Cause],
    accept: Callable[[Problem], bool],
) -> tuple[Problem, ...]:
    """유형마다 많아야 하나씩, 회사 하나에서 정한 수까지만 만든다."""
    found: list[Problem] = []
    for cause in causes:
        if len(found) == _PER_COMPANY:
            break
        for table in rng.sample(tables, min(len(tables), _MAX_TABLES)):
            if (broken := inject(table, cause, rng, accept)) is not None:
                found.append(broken)
                break
    return tuple(found)


def build(
    rows: Sequence[Mapping[str, Any]], raw: Path, each: int
) -> tuple[list[Problem], list[Problem], dict[str, str]]:
    """앞의 회사부터 유형마다 each개가 찰 때까지. 쓴 회사와 접수번호도 돌려준다."""
    clear: list[Problem] = []
    unclear: list[Problem] = []
    used: dict[str, str] = {}

    def lacking(problems: Sequence[Problem], causes: Sequence[Cause]) -> tuple[Cause, ...]:
        counts = Counter(problem.cause for problem in problems)
        # 드문 유형을 놓치지 않게 가장 모자란 것부터 시도한다.
        order = sorted(causes, key=lambda cause: counts[cause])
        return tuple(cause for cause in order if counts[cause] < each)

    def normals() -> int:
        return sum(problem.cause is Cause.NONE for problem in clear)

    with ProcessPoolExecutor() as pool:
        for some in batched(rows, _BATCH, strict=False):
            wanted = _Wanted(normals() < each, lacking(clear, ERRORS), lacking(unclear, _UNCLEAR))
            if not (wanted.normal or wanted.clear or wanted.unclear):
                break
            # 함께 만드는 회사끼리 같은 유형에 몰리지 않게 시작하는 유형을 돌린다.
            turns = [wanted.turned(number * _PER_COMPANY) for number in range(len(some))]
            for company in pool.map(partial(_company, raw=raw), some, turns):
                offered = [(company.normal, "0", clear)] if company.normal else []
                for letter, made, chosen in (
                    ("c", company.clear, clear),
                    ("u", company.unclear, unclear),
                ):
                    numbered = ((p, _UNCLEAR.index(p.cause) + 1) for p in made)
                    offered += [(p, f"{letter}{number}", chosen) for p, number in numbered]
                for problem, name, chosen in offered:
                    if sum(p.cause is problem.cause for p in chosen) < each:
                        chosen.append(_named(problem, name))
                        used[company.corp] = company.rcept
    return clear, unclear, used


def _named(problem: Problem, name: str) -> Problem:
    return problem.model_copy(update={"id": f"eval-{problem.corp_code}-{name}"})


def excluded_corps(paths: Sequence[Path]) -> set[str]:
    """`[{"corp": …}]`, `["고유번호", …]`, `{"train": [{"corp": …}]}` 모양의 목록을 읽는다."""
    corps = set(COMPARISON_CORPS)
    for path in paths:
        body = json.loads(path.read_text(encoding="utf-8"))
        lists = body.values() if isinstance(body, dict) else [body]
        corps |= {row if isinstance(row, str) else row["corp"] for rows in lists for row in rows}
    return corps


def companies(sample: Path, exclude: Sequence[Path]) -> list[dict[str, str]]:
    """뺄 회사를 뺀 목록. 순서는 늘 같게 섞는다."""
    excluded = excluded_corps(exclude)
    rows = json.loads(sample.read_text(encoding="utf-8"))
    rows = sorted((r for r in rows if r["corp"] not in excluded), key=lambda r: r["corp"])
    random.Random(0).shuffle(rows)  # noqa: S311
    return rows


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--sample", type=Path, required=True, help="회사와 접수번호 목록")
    parser.add_argument("--raw", type=Path, required=True, help="XBRL 압축 파일 폴더")
    parser.add_argument("--exclude", type=Path, action="append", default=[], help="뺄 회사 목록")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--each", type=int, default=100, help="유형마다 만들 문제 수")
    args = parser.parse_args(argv)

    rows = companies(args.sample, args.exclude)
    clear, unclear, used = build(rows, args.raw, args.each)
    save_problems(args.out / "clear.jsonl", clear)
    save_problems(args.out / "unclear.jsonl", unclear)
    listed = [{"corp": corp, "rcept": rcept} for corp, rcept in used.items()]
    text = json.dumps(listed, ensure_ascii=False, indent=1)
    (args.out / "companies.json").write_text(f"{text}\n", encoding="utf-8")

    short = False
    print(f"회사 {len(rows)}곳 중 {len(listed)}곳 사용")
    kinds = (("clear", clear, (*ERRORS, Cause.NONE)), ("unclear", unclear, _UNCLEAR))
    for name, problems, causes in kinds:
        counts = Counter(problem.cause for problem in problems)
        print(f"{name}: {len(problems)}개")
        for cause in causes:
            lacking = counts[cause] < args.each
            # 코드가 못 좁히는 문제는 있는 만큼만 쓴다.
            short |= lacking and name == "clear"
            print(f"  {cause}: {counts[cause]}{' (모자람)' if lacking else ''}")
    return int(short)


if __name__ == "__main__":
    sys.exit(main())
