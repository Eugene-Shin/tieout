"""심은 오류가 실제 정정과 쉽게 구별되는지 유형마다 잰다.

    uv run python -m eval.synthetic.realism --pairs pairs.jsonl --set eval-set.json \\
        --raw data/corrections/raw --synthetic clear.jsonl --out realism.md

회사가 고친 금액이 들어 있던 합계 표와 오류를 심은 합계 표를 같은 특징으로 나타내, 특징만으로 둘을
가를 수 있는지 AUC로 본다. 0.5면 구별되지 않고 1이면 늘 구별된다. 결과는 유형을 버리거나 비율을
조정하는 데만 쓴다. 정정공시의 금액이나 표는 저장하지 않고 학습 문제에도 넣지 않는다.
"""

import argparse
import json
import random
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from decimal import Decimal
from functools import partial
from math import log, log10, pi
from pathlib import Path
from statistics import fmean, median, pvariance
from typing import Any

from eval.corrections.build import Kind
from eval.corrections.diff import Pattern
from eval.corrections.score import places_of, target_of, xbrl_path
from training.problem import Cause, Problem, load_problems
from worker.normalize.schema import normalize
from worker.normalize.taxonomy import load_taxonomies
from worker.parsing.xbrl import load_report
from worker.verifier.calculation import verify_calculations
from worker.verifier.table import SumTable, SumTables, calculation_rule

ROOT = Path(__file__).resolve().parents[2]
CAUSES = {
    Pattern.SIGN: Cause.SIGN,
    Pattern.UNIT: Cause.UNIT,
    Pattern.PERIOD: Cause.PRIOR,
    Pattern.SCOPE: Cause.SCOPE,
    Pattern.ITEM: Cause.MOVED,
    # 이웃한 두 자리가 바뀐 것보다 넓다. 가장 가까운 것끼리 견준다.
    Pattern.TYPO: Cause.TRANSPOSED,
}
# 두 행이 서로 바뀐 것도 다른 항목에 적은 실제 정정과 견준다.
_COMPARED = {**{cause: cause for cause in CAUSES.values()}, Cause.LABEL: Cause.MOVED}
EASY = 0.8
_FOLDS = 5
_MIN_SAMPLES = 10


@dataclass(frozen=True)
class Sample:
    corp: str
    cause: Cause
    # 틀린 금액이 든 합계가 맞지 않는지. 합계 표에 없는 금액이면 None.
    breaks_sum: bool | None
    features: Mapping[str, float] = field(default_factory=dict)


def synthetic_sample(problem: Problem) -> Sample | None:
    if not problem.rows:
        return None
    rows = [problem.row_ids.index(row) for row in problem.rows]
    features = _features(problem, rows, rows[0], _original(problem, rows))
    return Sample(problem.corp_code, problem.cause, problem.has_error(), features)


def _original(problem: Problem, rows: Sequence[int]) -> Decimal:
    if problem.cause is Cause.LABEL:
        return problem.lines[rows[1]].shown
    # 잘못된 계산식은 금액이 틀리지 않았다.
    return problem.lines[rows[0]].shown if problem.original is None else problem.original


def real_samples(pair: Mapping[str, Any], raw: Path) -> list[Sample]:
    """공시마다 유형 하나에 금액 하나. 많이 고친 공시가 결과를 좌우하지 않게 한다."""
    report = normalize(load_report(xbrl_path(raw, pair["before"])), load_taxonomies(ROOT)).report
    contexts = {fact.context.id: fact.context for fact in report.facts}
    sums = SumTables(report)
    changes = {target_of(change): change for change in pair["changes"]}
    tables: list[tuple[SumTable, bool, list[int], list[Mapping[str, Any]]]] = []
    for finding in verify_calculations(report, calculation_rule()):
        placed = [places_of(finding, contexts, (item,)) for item in finding.evidence]
        found = [(i, changes[p]) for i, many in enumerate(placed) for p in many if p in changes]
        if found and (table := sums.of(finding)):
            rows = [index for index, _ in found]
            tables.append((table, finding.cause is not None, rows, [c for _, c in found]))
    rng = random.Random(pair["before"])  # noqa: S311
    samples = []
    for pattern, cause in CAUSES.items():
        if all(change["pattern"] != pattern for change in pair["changes"]):
            continue
        choices = [
            (table, broken, rows, row, change)
            for table, broken, rows, changed in tables
            for row, change in zip(rows, changed, strict=True)
            if change["pattern"] == pattern
        ]
        if not choices:
            samples.append(Sample(pair["corp"], cause, None))
            continue
        table, broken, rows, row, change = rng.choice(choices)
        features = _features(table, rows, row, Decimal(change["after"] or 0))
        samples.append(Sample(pair["corp"], cause, broken, features))
    return samples


def _features(
    table: SumTable, rows: Sequence[int], row: int, original: Decimal
) -> dict[str, float]:
    line, total = table.lines[row], table.lines[0]
    before, after = abs(line.shown), abs(original)
    return {
        "표의 행 수": len(table.lines),
        "틀린 행 수": len(set(rows)),
        "틀린 행이 합계임": float(row == 0),
        "틀린 금액의 자릿수": _digits(line.shown),
        "합계에서 차지하는 크기": _digits(line.shown) - _digits(total.shown),
        "고친 크기": abs(_log(before) - _log(after)),
        "표시 단위의 자릿수": -float(line.decimals or 0),
        "전기 금액이 없는 행의 비율": fmean(item.prior is None for item in table.lines),
        "연결 재무제표임": float(table.scope == "연결"),
    }


def _digits(value: Decimal) -> float:
    return _log(abs(value))


def _log(value: Decimal) -> float:
    return log10(value) if value > 0 else 0.0


def auc(first: Sequence[float], second: Sequence[float]) -> float:
    """두 무리에서 하나씩 뽑았을 때 특징이 순서를 가르는 확률. 방향은 보지 않아 0.5 이상이다."""
    wins = sum((a < b) + (a == b) / 2 for a in first for b in second)
    share = wins / (len(first) * len(second))
    return max(share, 1 - share)


def joint_auc(real: Sequence[Sample], synthetic: Sequence[Sample]) -> float:
    """모든 특징을 함께 쓴 AUC. 회사를 나눠, 보지 않은 회사로 잰다(가우시안 나이브 베이즈)."""
    corps = sorted({sample.corp for sample in (*real, *synthetic)})
    random.Random(0).shuffle(corps)  # noqa: S311
    fold = {corp: number % _FOLDS for number, corp in enumerate(corps)}
    scores: tuple[list[float], list[float]] = ([], [])
    for held in range(_FOLDS):
        models = [_fit([s for s in many if fold[s.corp] != held]) for many in (real, synthetic)]
        for many, collected in zip((real, synthetic), scores, strict=True):
            for sample in many:
                if fold[sample.corp] == held:
                    collected.append(
                        _likelihood(models[1], sample) - _likelihood(models[0], sample)
                    )
    wins = sum((a < b) + (a == b) / 2 for a in scores[0] for b in scores[1])
    # 처음 보는 회사에서 거꾸로 맞으면 구별하지 못한 것이다.
    return max(0.5, wins / (len(scores[0]) * len(scores[1])))


type _Model = Mapping[str, tuple[float, float]]


def _fit(samples: Sequence[Sample]) -> _Model:
    columns: dict[str, list[float]] = defaultdict(list)
    for sample in samples:
        for name, value in sample.features.items():
            columns[name].append(value)
    # 값이 모두 같은 특징이 하나만 다르다고 확률이 0이 되지 않게 분산에 아래 끝을 둔다.
    return {name: (fmean(v), pvariance(v) + 0.01) for name, v in columns.items()}


def _likelihood(model: _Model, sample: Sample) -> float:
    total = 0.0
    for name, (center, spread) in model.items():
        total -= (sample.features[name] - center) ** 2 / (2 * spread) + log(2 * pi * spread) / 2
    return total


def report(real: Sequence[Sample], synthetic: Sequence[Sample]) -> str:
    lines = [
        "# 심은 오류와 실제 정정의 구별",
        "",
        "| 유형 | 실제 정정 | 그중 합계가 어긋남 | 심은 문제 | 특징을 모두 쓴 AUC | 판단 |",
        "|---|---:|---:|---:|---:|---|",
    ]
    details = [
        "",
        "| 유형 | 특징 | 실제 중앙값 | 심은 문제 중앙값 | AUC |",
        "|---|---|---:|---:|---:|",
    ]
    for cause, actual in _COMPARED.items():
        mine = [sample for sample in real if sample.cause is actual]
        tabled = [sample for sample in mine if sample.features]
        planted = [sample for sample in synthetic if sample.cause is cause]
        if not mine or not planted:
            continue
        broken = fmean(bool(sample.breaks_sum) for sample in mine)
        enough = min(len(tabled), len(planted)) >= _MIN_SAMPLES
        joint = joint_auc(tabled, planted) if enough else None
        opinion = "표본이 모자람" if joint is None else "쉽게 구별됨" if joint > EASY else "비슷함"
        shown = "-" if joint is None else f"{joint:.2f}"
        lines.append(
            f"| {cause} | {len(mine)} | {broken:.0%} | {len(planted)} | {shown} | {opinion} |"
        )
        if enough:
            details += _feature_rows(cause, tabled, planted)
    note = f"합계 표에 든 금액만 AUC에 쓴다. 두 무리가 모두 {_MIN_SAMPLES}개 이상일 때 잰다."
    return "\n".join([*lines, "", note, *details]) + "\n"


def _feature_rows(cause: Cause, real: Sequence[Sample], planted: Sequence[Sample]) -> list[str]:
    rows = []
    for name in real[0].features:
        ours, theirs = ([sample.features[name] for sample in many] for many in (real, planted))
        rows.append((auc(ours, theirs), name, median(ours), median(theirs)))
    rows.sort(reverse=True)
    return [f"| {cause} | {name} | {a:.2f} | {b:.2f} | {value:.2f} |" for value, name, a, b in rows]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--pairs", type=Path, required=True, help="바뀐 금액(pairs.jsonl)")
    parser.add_argument("--set", type=Path, required=True, help="평가할 공시(eval-set.json)")
    parser.add_argument("--raw", type=Path, required=True, help="고치기 전 xbrl/이 있는 폴더")
    parser.add_argument("--synthetic", type=Path, action="append", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    # 회계처리 오류를 고쳐 다시 작성한 공시는 잘못 적은 금액이 아니라서 견주지 않는다.
    wanted = {
        r["after"] for r in json.loads(args.set.read_text("utf-8")) if r["kind"] == Kind.CLERICAL
    }
    pairs = [json.loads(line) for line in args.pairs.read_text(encoding="utf-8").splitlines()]
    pairs = [pair for pair in pairs if pair["after"] in wanted]
    with ProcessPoolExecutor() as pool:
        real = [s for many in pool.map(partial(real_samples, raw=args.raw), pairs) for s in many]
    problems = [problem for path in args.synthetic for problem in load_problems(path)]
    synthetic = [sample for problem in problems if (sample := synthetic_sample(problem))]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(report(real, synthetic), encoding="utf-8")
    print(report(real, synthetic))
    return 0


if __name__ == "__main__":
    sys.exit(main())
