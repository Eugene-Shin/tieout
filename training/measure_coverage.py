"""코드가 찾지 못한 줄 묶음을 모델이 얼마나 찾는지 잰다. 학습에는 쓰지 않는다.

    uv run python -m training.measure_coverage build 공시-원본-폴더 data/training/coverage.jsonl
    uv run python -m training.measure_coverage ask data/training/coverage.jsonl result.jsonl \\
        --model local

묻는 말과 확인은 서비스(worker/harness/coverage.py)의 것을 그대로 쓴다. 질문 파일에는 실제 공시의
줄 이름과 금액이 들어가므로 커밋하지 않는다. ask를 다시 실행하면 이미 답한 질문은 건너뛴다.
"""

import argparse
import random
import sys
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from threading import Lock

from pydantic import BaseModel, ConfigDict

from worker.harness.coverage import choose
from worker.harness.explain import Explanation, Model, State
from worker.harness.model import ChatModel, load_endpoints
from worker.parsing.audited import load_audited
from worker.parsing.statements import load_statements
from worker.verifier.audited_amount import verify_audited_amounts
from worker.verifier.coverage import CoverageTable, CoverageTables
from worker.verifier.grouping import Group
from worker.verifier.rule import Check, load_rules

ROOT = Path(__file__).resolve().parents[1]
# 답마다 금액이나 줄을 무작위로 바꿔 보는 횟수.
_TRIALS = 1000


class Question(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    table: CoverageTable


class Result(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    state: State
    reason: str
    # 찾은 묶음. 없으면 비어 있다.
    printed: tuple[int, ...] = ()
    audited: tuple[int, ...] = ()
    note: str = ""
    text: str = ""
    answers: tuple[str, ...] = ()
    problems: tuple[tuple[str, ...], ...] = ()
    finished: tuple[bool, ...] = ()
    tokens: tuple[int, ...] = ()
    cost: float = 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="공시 원본에서 질문을 만든다")
    build.add_argument("documents", type=Path)
    build.add_argument("questions", type=Path)
    ask = commands.add_parser("ask", help="모델에 묻고 결과를 센다")
    ask.add_argument("questions", type=Path)
    ask.add_argument("results", type=Path)
    ask.add_argument("--model", default="local")
    ask.add_argument("--sample", type=int, help="무작위로 고를 질문 수. 없으면 모두")
    ask.add_argument("--budget", type=float, help="쓴 돈이 이 달러를 넘으면 더 묻지 않는다")
    ask.add_argument("--workers", type=int, default=8)
    args = parser.parse_args(argv)
    if args.command == "build":
        count = _build(args.documents, args.questions)
        print(f"질문 {count}개")
        return 0
    questions = _load(args.questions)
    if args.sample is not None:
        questions = random.Random(0).sample(questions, min(args.sample, len(questions)))  # noqa: S311
    model = ChatModel(load_endpoints()[args.model])
    measure(questions, args.results, model, budget=args.budget, workers=args.workers)
    print(summary(questions, args.results))
    return 0


# ── 질문 만들기 ────────────────────────────────────────────


def _build(documents: Path, out: Path) -> int:
    with ProcessPoolExecutor() as pool:
        found = [q for some in pool.map(_questions, sorted(documents.glob("*.zip"))) for q in some]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(f"{q.model_dump_json()}\n" for q in found), encoding="utf-8")
    return len(found)


def _questions(path: Path) -> list[Question]:
    (rule,) = (rule for rule in load_rules(ROOT) if rule.check is Check.AUDITED_AMOUNT)
    try:
        statements, audited = load_statements(path), load_audited(path)
    except ValueError as error:
        print(f"건너뜀 {path.name}: {error}", file=sys.stderr)
        return []
    tables = CoverageTables(rule, statements, audited)
    found: dict[str, Question] = {}
    for finding in verify_audited_amounts(rule, statements, audited):
        open_line = tables.of(finding)
        if open_line is not None and not open_line.table.is_searched:
            name = f"{path.stem}-{finding.statement[-2:]}-{finding.evidence[0].location.line}"
            found[name] = Question(id=name, table=open_line.table)
    return list(found.values())


def _load(path: Path) -> list[Question]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [Question.model_validate_json(line) for line in lines if line]


# ── 재기 ──────────────────────────────────────────────────


def measure(
    questions: Sequence[Question],
    results: Path,
    model: Model,
    *,
    budget: float | None = None,
    workers: int = 1,
) -> None:
    before = _results(results)
    # 답을 받지 못한 질문은 다시 묻는다.
    done = {row.id for row in before if row.state is not State.FAILED}
    lock, costs = Lock(), [row.cost for row in before]
    results.parent.mkdir(parents=True, exist_ok=True)

    def ask(question: Question) -> None:
        if budget is not None and sum(costs) >= budget:
            return
        row = _result(question, *choose(question.table, model))
        with lock, results.open("a", encoding="utf-8") as file:
            costs.append(row.cost)
            file.write(f"{row.model_dump_json()}\n")

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(ask, [q for q in questions if q.id not in done]))


def _result(question: Question, group: Group | None, result: Explanation) -> Result:
    replies = [attempt.reply for attempt in result.attempts]
    return Result(
        id=question.id,
        state=result.state,
        reason=result.reason,
        printed=group.printed if group else (),
        audited=group.audited if group else (),
        note=question.table.note(group) if group else "",
        text=result.text,
        answers=tuple(reply.content for reply in replies),
        problems=tuple(attempt.problems for attempt in result.attempts),
        finished=tuple(reply.finished for reply in replies),
        tokens=tuple(reply.usage.get("completion_tokens") or 0 for reply in replies),
        cost=sum(reply.usage.get("cost") or 0 for reply in replies),
    )


def _results(path: Path) -> list[Result]:
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [Result.model_validate_json(line) for line in lines if line]


def summary(questions: Sequence[Question], results: Path) -> str:
    tables = {question.id: question.table for question in questions}
    # 다시 물은 질문은 마지막 답만 센다.
    rows = {row.id: row for row in _results(results) if row.id in tables}.values()
    found = [row for row in rows if row.audited]
    rng = random.Random(0)  # noqa: S311
    changed = sum(_with_other_amount(tables[r.id], r, rng) for r in found for _ in range(_TRIALS))
    picked = sum(_with_other_lines(tables[r.id], r, rng) for r in found for _ in range(_TRIALS))
    trials = len(found) * _TRIALS
    first = sum(len(row.answers) == 1 for row in found)
    return "\n".join(
        [
            f"답함 {len(rows)}/{len(questions)}, 묶음을 찾음 {len(found)} (첫 답 {first})",
            f"답을 받지 못함 {sum(row.state is State.FAILED for row in rows)},"
            f" 길이 상한에서 잘린 답이 있음 {sum(not all(row.finished) for row in rows)}",
            f"설명할 줄의 금액을 무작위로 바꿔도 맞은 것 {changed}/{trials}",
            f"같은 수의 다른 줄을 무작위로 골라 맞은 것 {picked}/{trials}",
            f"비용 {sum(row.cost for row in _results(results)):.4f}달러",
        ]
    )


def _with_other_amount(table: CoverageTable, row: Result, rng: random.Random) -> bool:
    target = table.printed[table.target]
    current, prior = (value * Decimal(rng.uniform(0.5, 1.5)) for value in target.values)
    lines = list(table.printed)
    lines[table.target] = target.model_copy(update={"values": (current, prior)})
    other = table.model_copy(update={"printed": tuple(lines)})
    return other.chosen(row.printed, row.audited) is not None


def _with_other_lines(table: CoverageTable, row: Result, rng: random.Random) -> bool:
    others = [i for i in range(len(table.printed)) if i != table.target]
    mine = sorted([table.target, *rng.sample(others, len(row.printed) - 1)])
    theirs = sorted(rng.sample(range(len(table.audited)), len(row.audited)))
    group = table.chosen(mine, theirs)
    # 우연히 같은 묶음을 다시 고른 것은 세지 않는다.
    return group is not None and (group.printed, group.audited) != (row.printed, row.audited)


if __name__ == "__main__":
    sys.exit(main())
