"""정상 공시에서 시험 학습용 문제를 만든다.

    uv run python -m training.datasets.build --sample sample-300.json --raw xbrl/ \\
        --exclude holdout-300.json --out data/training/pilot

회사 하나에서 문제 4개를 만들고, 회사 단위로 학습과 평가를 나눈다. 불일치가 하나라도 나온
공시는 정상이라고 볼 수 없어 쓰지 않는다. 실제 공시의 값이 들어가므로 결과는 커밋하지 않는다.
"""

import argparse
import json
import random
import sys
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from training.inject.calculation import inject, round_total
from training.problem import Cause, Line, Problem, save_problems
from worker.parsing.model import Fact, Period, Scope, XbrlReport
from worker.parsing.xbrl import XbrlFormatError, load_report
from worker.verifier.calculation import SCOPE_AXIS, SCOPE_MEMBERS, verify_calculations
from worker.verifier.finding import Finding, Verdict
from worker.verifier.rule import load_rules

ROOT = Path(__file__).resolve().parents[2]
RULE_ID = "xbrl-calculation-linkbase"

# docs/model-comparison.md의 비교 문항에 쓴 회사.
COMPARISON_CORPS = frozenset(
    {
        "00126380",
        "00298270",
        "00141529",
        "00108241",
        "00145109",
        "00413046",
        "00120526",
        "00231363",
        "00266961",
        "00159023",
    }
)

PER_COMPANY = 4
# 합계를 뺀 세부 항목 수. 너무 적으면 추측으로 맞고, 많으면 프롬프트가 길어진다.
MIN_ITEMS, MAX_ITEMS = 3, 12
ERRORS = tuple(cause for cause in Cause if cause is not Cause.NONE)
# 원인 하나에 살펴볼 표의 수.
_MAX_TABLES = 5

type _Values = Mapping[tuple[Scope, str, Period], Fact]


class TooFewCompaniesError(Exception):
    """조건에 맞는 회사가 모자란다."""


@dataclass(frozen=True)
class _Company:
    corp: str
    rcept: str
    problems: tuple[Problem, ...]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", type=Path, required=True, help="회사와 접수번호 목록")
    parser.add_argument("--raw", type=Path, required=True, help="XBRL 압축 파일 폴더")
    parser.add_argument("--exclude", type=Path, action="append", default=[], help="뺄 회사 목록")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "training" / "pilot")
    parser.add_argument("--train-companies", type=int, default=40)
    parser.add_argument("--eval-companies", type=int, default=10)
    args = parser.parse_args(argv)

    excluded = COMPARISON_CORPS | {row["corp"] for path in args.exclude for row in _rows(path)}
    rows = [row for row in _rows(args.sample) if row["corp"] not in excluded]
    # 표본의 순서(규모, 업종)와 상관없이 고르고, 다시 돌려도 같은 회사가 나오게 한다.
    random.Random(0).shuffle(rows)  # noqa: S311
    wanted = args.train_companies + args.eval_companies
    companies: list[_Company] = []
    for company in _companies(rows, args.raw):
        companies.append(company)
        if len(companies) == wanted:
            break
    if len(companies) < wanted:
        raise TooFewCompaniesError(f"회사 {wanted}곳이 필요한데 {len(companies)}곳만 쓸 수 있다")

    splits = {
        "train": companies[: args.train_companies],
        "eval": companies[args.train_companies :],
    }
    for name, members in splits.items():
        problems = [problem for company in members for problem in company.problems]
        save_problems(args.out / f"{name}.jsonl", problems)
        print(f"{name}: 회사 {len(members)}곳, 문제 {len(problems)}개")
    listed = {
        name: [{"corp": c.corp, "rcept": c.rcept} for c in members]
        for name, members in splits.items()
    }
    text = json.dumps(listed, ensure_ascii=False, indent=1)
    (args.out / "companies.json").write_text(f"{text}\n", encoding="utf-8")
    return 0


def _rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    return rows


def _companies(rows: Iterable[Mapping[str, Any]], raw: Path) -> Iterator[_Company]:
    # 원인이 고르게 나오도록 회사마다 이어서 돌린다.
    turn = 0
    for row in rows:
        corp, rcept = row["corp"], row["rcept"]
        try:
            report = load_report(raw / f"{rcept}_11011.zip")
        except XbrlFormatError as error:
            print(f"건너뜀 {rcept}: {error}", file=sys.stderr)
            continue
        tables = clean_tables(report, corp, rcept)
        problems = _problems(tables, turn, random.Random(corp))  # noqa: S311
        if len(problems) == PER_COMPANY:
            turn += PER_COMPANY - 1
            yield _Company(corp, rcept, problems)


def _problems(tables: Sequence[Problem], turn: int, rng: random.Random) -> tuple[Problem, ...]:
    """정상 1개와 오류 3개. 원인마다 다른 표를 쓰되 표가 모자라면 다시 쓴다."""
    if not tables:
        return ()
    normal = rng.choice(tables)
    # 정상 문제의 절반은 반올림 차이가 있게 만든다. 차이가 0인지만 보는 습관을 막는다.
    if rng.random() < 0.5:
        normal = round_total(normal) or normal
    problems = [normal]
    for offset in range(PER_COMPANY - 1):
        cause = ERRORS[(turn + offset) % len(ERRORS)]
        for table in rng.sample(tables, min(len(tables), _MAX_TABLES)):
            if (broken := inject(table, cause, rng)) is not None:
                problems.append(broken)
                break
    corp = tables[0].corp_code
    return tuple(
        problem.model_copy(update={"id": f"{corp}-{number}"})
        for number, problem in enumerate(problems, start=1)
    )


def clean_tables(report: XbrlReport, corp: str, rcept: str) -> tuple[Problem, ...]:
    """불일치가 없는 공시의 합계 표. 가장 최근 기간만 쓰고 전기와 다른 재무제표 값을 붙인다."""
    (rule,) = (rule for rule in load_rules(ROOT) if rule.id == RULE_ID)
    findings = verify_calculations(report, rule)
    if any(f.verdict in {Verdict.ERROR, Verdict.POSSIBLE} for f in findings):
        return ()
    consistent = [f for f in findings if f.verdict is Verdict.CONSISTENT and not f.missing]
    if not consistent:
        return ()
    latest = max(f.period.end for f in consistent if f.period is not None)
    values = _values(report)
    tables: dict[tuple[str, ...], Problem] = {}
    for finding in consistent:
        if finding.period is None or finding.period.end != latest:
            continue
        if table := _table(report, finding, values, corp, rcept):
            # 같은 합계가 여러 표에 선언돼 있으면 하나만 쓴다.
            tables.setdefault((table.scope, *(line.concept for line in table.lines)), table)
    return tuple(tables.values())


def _table(
    report: XbrlReport, finding: Finding, values: _Values, corp: str, rcept: str
) -> Problem | None:
    scope, period = finding.scope, finding.period
    if scope is None or period is None:
        return None
    if not MIN_ITEMS <= len(finding.evidence) - 1 <= MAX_ITEMS:
        return None
    other = Scope.SEPARATE if scope is Scope.CONSOLIDATED else Scope.CONSOLIDATED
    prior = _year_before(period)

    def value(where: Scope, concept: str, when: Period | None) -> Decimal | None:
        fact = values.get((where, concept, when)) if when else None
        return fact.value if fact else None

    lines = []
    for item in finding.evidence:
        fact = values[(scope, item.concept, period)]
        if fact.value is None or fact.precision is None:
            return None
        lines.append(
            Line(
                concept=item.concept,
                label=report.label(item.concept),
                weight=item.weight,
                shown=fact.value,
                decimals=fact.precision.digits,
                prior=value(scope, item.concept, prior),
                other_scope=value(other, item.concept, period),
            )
        )
    labels = {line.label for line in lines}
    if len(labels) != len(lines) or sum(line.shown != 0 for line in lines) <= MIN_ITEMS:
        return None
    table = Problem(
        id=rcept,
        corp_code=corp,
        rcept_no=rcept,
        scope=scope,
        start=period.start,
        end=period.end,
        lines=tuple(lines),
    )
    return None if table.has_error() else table


def _values(report: XbrlReport) -> _Values:
    """재무제표 본문 값. 같은 항목이 여러 번 보고되면 처음 것을 쓴다."""
    scopes = {frozenset({(SCOPE_AXIS, SCOPE_MEMBERS[scope])}): scope for scope in Scope}
    values: dict[tuple[Scope, str, Period], Fact] = {}
    for fact in report.facts:
        scope = scopes.get(fact.context.dimensions)
        if scope is not None and fact.value is not None:
            values.setdefault((scope, fact.concept, fact.context.period), fact)
    return values


def _year_before(period: Period) -> Period | None:
    try:
        start = period.start and period.start.replace(year=period.start.year - 1)
        return Period(end=period.end.replace(year=period.end.year - 1), start=start)
    except ValueError:  # 2월 29일
        return None


if __name__ == "__main__":
    sys.exit(main())
