"""코드가 찾지 못한 줄 묶음을 모델이 얼마나 찾는지 잰다. 학습에는 쓰지 않는다.

    uv run python -m training.measure_coverage build 공시-원본-폴더 data/training/coverage.jsonl
    uv run python -m training.measure_coverage ask data/training/coverage.jsonl result.jsonl \\
        --model local

묻는 말과 확인은 서비스(worker/harness/coverage.py)의 것을 그대로 쓴다. 질문 파일에는 실제 공시의
줄 이름과 금액이 들어가므로 커밋하지 않는다. ask를 다시 실행하면 이미 답한 질문은 건너뛴다.
--max-tokens로 서비스보다 길게 답하게 하면, 서비스의 상한을 넘긴 답으로 찾은 묶음을 따로 센다.
"""

import argparse
import random
import sys
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from threading import Lock

import httpx
from pydantic import BaseModel, ConfigDict

from worker.harness.coverage import choose
from worker.harness.explain import Explanation, Model, State
from worker.harness.model import ChatModel, load_endpoints
from worker.harness.prompt import read_json
from worker.parsing.audited import load_audited
from worker.parsing.statements import load_statements
from worker.verifier.audited_amount import verify_audited_amounts
from worker.verifier.coverage import CoverageTable, CoverageTables
from worker.verifier.grouping import Group
from worker.verifier.rule import Check, load_rules

ROOT = Path(__file__).resolve().parents[1]
# 답마다 금액이나 줄을 무작위로 바꿔 보는 횟수.
_TRIALS = 1000
# 여러 질문이 GPU를 나눠 쓰면 긴 답 하나에 수십 분이 걸린다.
_TIMEOUT = httpx.Timeout(7200, connect=15)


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
    ask.add_argument("--max-tokens", type=int, help="답 토큰 상한. 없으면 서비스와 같다")
    args = parser.parse_args(argv)
    if args.command == "build":
        count = _build(args.documents, args.questions)
        print(f"질문 {count}개")
        return 0
    questions = _load(args.questions)
    if args.sample is not None:
        questions = random.Random(0).sample(questions, min(args.sample, len(questions)))  # noqa: S311
    endpoint = load_endpoints()[args.model]
    limit = args.max_tokens or endpoint.max_tokens
    with httpx.Client(timeout=_TIMEOUT) as http:
        model = ChatModel(endpoint.model_copy(update={"max_tokens": limit}), http)
        measure(questions, args.results, model, budget=args.budget, workers=args.workers)
    print(summary(questions, args.results, endpoint.max_tokens))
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


def _is_cut(row: Result) -> bool:
    """잘린 답이 있고 끝내 확인을 통과한 답이 없다. 묶음이 없다고 답한 것은 통과한 답이다."""
    return not all(row.finished) and bool(row.problems[-1])


def summary(questions: Sequence[Question], results: Path, limit: int) -> str:
    """limit은 서비스의 답 토큰 상한. 이보다 긴 답이 있어야 찾은 묶음을 나눠 센다."""
    tables = {question.id: question.table for question in questions}
    # 답을 받지 못해 다시 물은 질문은 마지막 답만 센다.
    rows = {row.id: row for row in _results(results) if row.id in tables}.values()
    found = [row for row in rows if row.audited]
    first = sum(len(row.answers) == 1 for row in found)
    short = sum(max(row.tokens) <= limit for row in found)
    exact = sum(_is_exact(row) for row in found)
    rng = random.Random(0)  # noqa: S311
    changed = sum(_with_other_amount(tables[r.id], r, rng) for r in found for _ in range(_TRIALS))
    picked = sum(_with_other_lines(tables[r.id], r, rng) for r in found for _ in range(_TRIALS))
    trials = len(found) * _TRIALS
    return "\n".join(
        [
            f"답함 {len(rows)}/{len(questions)}, 묶음을 찾음 {len(found)}",
            f"  첫 답 {first}, 되물은 답 {len(found) - first}",
            f"  {limit:,}토큰 안에서 {short}, 넘겨서 {len(found) - short}",
            f"  고른 줄이 모두 필요함 {exact}, 필요 없는 줄을 뺀 뒤 맞음 {len(found) - exact}",
            f"{limit:,}토큰을 넘긴 답이 있는 질문"
            f" {sum(max(row.tokens, default=0) > limit for row in rows)}",
            f"답이 잘려 찾지 못함 {sum(map(_is_cut, rows))},"
            f" 답을 받지 못함 {sum(row.state is State.FAILED for row in rows)}",
            f"설명할 줄의 금액을 무작위로 바꿔도 맞은 것 {changed}/{trials}",
            f"같은 수의 다른 줄을 무작위로 골라 맞은 것 {picked}/{trials}",
            f"비용 {sum(row.cost for row in _results(results)):.4f}달러",
        ]
    )


def _is_exact(row: Result) -> bool:
    """모델이 고른 줄을 하나도 빼지 않고 합이 맞았는지."""
    answer = read_json(row.answers[-1])
    if not isinstance(answer, dict):
        raise TypeError(f"{row.id}: 통과한 답이 JSON 객체가 아니다")
    return (len({*answer["printed"]}), len({*answer["audited"]})) == (
        len(row.printed),
        len(row.audited),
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
