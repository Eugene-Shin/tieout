"""고치기 전 공시를 검증해, 회사가 나중에 고친 금액을 지적했는지 유형과 회사 크기별로 잰다.

    uv run python -m eval.corrections.score --pairs pairs.jsonl --set eval-set.json \\
        --raw data/raw/opendart --out data/corrections/score

- 찾음: 지적의 근거에 회사가 고친 금액이 항목, 기간, 연결·별도까지 같게 들어 있다.
- 고친 뒤의 XBRL에도 같은 지적이 남으면 다른 문제를 지적한 것이므로 찾은 것으로 세지 않는다.

모델은 판정을 바꾸지 않으므로 어떤 모델을 붙여도 여기의 재현율은 같다. 결과는 평가에만 쓰고
규칙을 고치는 데 쓰지 않는다.
"""

import argparse
import json
import sys
import time
import zipfile
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from enum import StrEnum
from functools import partial
from pathlib import Path
from statistics import mean, median
from typing import Any

from eval.corrections.build import Kind
from eval.corrections.diff import current_name
from eval.corrections.market import size_band, size_table
from eval.intervals import rate
from eval.synthetic.tables import code_choices, settled
from worker.harness.explain import State, explain
from worker.harness.model import ModelError, Reply
from worker.harness.pipeline import Verification, verify_filing
from worker.harness.trace import Trace
from worker.parsing.model import Context, Period, Scope
from worker.parsing.xbrl import XbrlFormatError
from worker.verifier.calculation import SCOPE_MEMBERS
from worker.verifier.finding import Evidence, Finding, Verdict
from worker.verifier.table import RULE_ID, SumTables

# 확실한 것부터.
FLAGGED = (Verdict.ERROR, Verdict.POSSIBLE, Verdict.REVIEW)


class Outcome(StrEnum):
    """공시 하나의 결과. 놓쳤다면 왜 놓쳤는지."""

    FOUND = "찾음"
    REMAINS = "고친 뒤에도 같은 지적이 남음"
    AGREES = "비교했지만 서로 맞음"
    NOT_COMPARED = "비교한 규칙이 없음"
    UNREADABLE = "읽지 못함"


class _NoModel:
    """하네스가 모델에 묻는지만 본다."""

    def ask(self, _: list[dict[str, str]], /) -> Reply:
        raise ModelError("묻지 않음")


# 항목, 기간, 연결·별도와 자본 구성요소.
type Place = tuple[str, str, frozenset[str]]


def score_pair(pair: Mapping[str, Any], raw: Path) -> dict[str, Any]:
    changes = pair["changes"]
    row = {
        **{key: pair[key] for key in ("corp", "report", "before", "after", "kind", "pattern")},
        "assets": pair["assets"],
        "patterns": [change["pattern"] for change in changes],
    }
    nothing = {str(verdict): {"all": 0, "on_target": 0} for verdict in FLAGGED}
    document = raw / "document" / f"{pair['before']}.zip"
    started = time.monotonic()
    try:
        before = verify_filing(
            xbrl_path(raw, pair["before"]), document if document.is_file() else None, Trace()
        )
        seconds = time.monotonic() - started
        after = verify_filing(xbrl_path(raw, pair["after"]), None, Trace())
    except (XbrlFormatError, zipfile.BadZipFile) as error:
        # 읽지 못한 공시를 빼면 재현율이 실제보다 높아진다.
        return {
            **row,
            "found": [None] * len(changes),
            "flagged": nothing,
            "taxonomy": None,
            "note_tagging": None,
            "rules": 0,
            "rules_run": [],
            "seconds": None,
            "body": False,
            "sums": [],
            "outcome": Outcome.UNREADABLE,
            "problem": f"{type(error).__name__}: {error}",
        }

    remaining = {_identity(finding) for finding in after.findings if finding.cause}
    contexts = {fact.context.id: fact.context for fact in before.normalized.report.facts}
    targets = [target_of(change) for change in changes]
    flagged = {verdict: dict(counts) for verdict, counts in nothing.items()}
    found: list[Verdict | None] = [None] * len(changes)
    outcomes = {Outcome.NOT_COMPARED}
    for finding in before.findings:
        places = places_of(finding, contexts, finding.evidence)
        hits = [index for index, target in enumerate(targets) if target in places]
        if finding.cause is None:
            outcomes |= {Outcome.AGREES} if hits else set()
            continue
        counts = flagged[finding.verdict]
        counts["all"] += 1
        if _identity(finding) in remaining:
            outcomes |= {Outcome.REMAINS} if hits else set()
            continue
        outcomes |= {Outcome.FOUND} if hits else set()
        counts["on_target"] += bool(hits)
        for index in hits:
            found[index] = _surer(found[index], finding.verdict)
    metadata = before.normalized.report.metadata
    return {
        **row,
        "found": found,
        "flagged": flagged,
        "outcome": min(outcomes, key=list(Outcome).index),
        "taxonomy": before.normalized.version,
        "note_tagging": str(metadata.note_tagging),
        "sums": _sum_causes(before, contexts, dict(zip(targets, row["patterns"], strict=True))),
        **_coverage(before),
        "seconds": round(seconds, 2),
        "body": document.is_file() and not before.body_problem,
        "problem": "",
    }


def xbrl_path(raw: Path, rcept_no: str) -> Path:
    return next((raw / "xbrl").glob(f"{rcept_no}_*.zip"))


def _identity(finding: Finding) -> tuple[str, Scope | None, Period | None, str]:
    return finding.rule_id, finding.scope, finding.period, current_name(finding.total_concept)


def target_of(change: Mapping[str, Any]) -> Place:
    return change["concept"], change["period"], frozenset(change["dimensions"])


def places_of(
    finding: Finding, contexts: Mapping[str, Context], evidence: Iterable[Evidence]
) -> set[Place]:
    """지적의 근거가 가리키는 XBRL의 자리. 바뀐 금액의 목록과 같은 방식으로 적는다."""
    places: set[Place] = set()
    for item in evidence:
        # 본문의 금액 칸에도 XBRL 항목과 컨텍스트 이름이 적혀 있다.
        concept = current_name(item.location.concept or item.concept)
        if context := contexts.get(item.location.context_id):
            members = frozenset(current_name(member) for _, member in context.dimensions)
            places.add((concept, str(context.period), members))
        elif finding.period and finding.scope:
            members = frozenset({SCOPE_MEMBERS[finding.scope]})
            places.add((concept, str(finding.period), members))
    return places


def _sum_causes(
    result: Verification, contexts: Mapping[str, Context], changed: Mapping[Place, str]
) -> list[dict[str, Any]]:
    """합계 불일치마다 하네스가 모델에 묻는지, 묻는다면 코드에 남은 설명은 무엇인지."""
    tables = SumTables(result.normalized.report)
    sums = []
    for finding in result.findings:
        if finding.rule_id != RULE_ID or finding.cause is None:
            continue
        explained = explain(finding, tables, _NoModel())
        table = tables.of(finding)
        choices: list[str] = []
        if explained is None:
            handled = "규칙 엔진이 이유를 적음"
        elif explained.state is State.FAILED and table is not None:
            choices = [str(choice.cause) for choice in code_choices(table)]
            handled = str(settled(table))
        else:
            handled = explained.reason
        places = places_of(finding, contexts, finding.evidence)
        sums.append(
            {
                "verdict": finding.verdict,
                "handled": handled,
                "choices": sorted(choices),
                "corrected": sorted({changed[place] for place in places if place in changed}),
            }
        )
    return sums


def _surer(first: Verdict | None, second: Verdict) -> Verdict:
    return second if first is None else min(first, second, key=FLAGGED.index)


def _coverage(result: Verification) -> dict[str, Any]:
    rules: dict[str, bool] = defaultdict(bool)
    for finding in result.findings:
        rules[finding.rule_id] |= finding.verdict is not Verdict.NOT_VERIFIABLE
    return {"rules": len(rules), "rules_run": sorted(rule for rule, ran in rules.items() if ran)}


# ── 보고서 ─────────────────────────────────────────────────


def _changes_band(row: Mapping[str, Any]) -> str:
    count = len(row["patterns"])
    return "1~3개" if count <= 3 else "4~20개" if count <= 20 else "21개 이상"


_GROUPS: Mapping[str, Callable[[Mapping[str, Any]], str]] = {
    "오류 유형(대표 모양)": lambda row: row["pattern"],
    "회사 크기(고친 뒤 자산총계)": lambda row: size_band(row["assets"]),
    "보고서 종류": lambda row: row["report"].partition("]")[2].partition(" ")[0],
    "택사노미": lambda row: row["taxonomy"] or "알 수 없음",
    "주석 태깅": lambda row: row["note_tagging"] or "알 수 없음",
    "바뀐 금액 수": _changes_band,
}


def report(
    rows: Sequence[Mapping[str, Any]], market: Mapping[str, Mapping[str, int]] | None = None
) -> str:
    parts = ["# 정정공시 채점"]
    for kind in (Kind.CLERICAL, Kind.RESTATED):
        if members := [row for row in rows if row["kind"] == kind]:
            parts += [f"## {kind}", *_kind_report(members)]
            if market:
                parts += ["### 회사 크기별 정정", size_table(members, market)]
    return "\n\n".join(parts) + "\n"


def _kind_report(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    unread = sum(bool(row["problem"]) for row in rows)
    corps = len({row["corp"] for row in rows})
    parts = [
        f"공시 {len(rows)}건, 회사 {corps}곳. 읽지 못한 공시 {unread}건은 찾지 못한 것으로 셌다.",
        "공시마다 고친 금액을 하나라도 찾았는지 센다. 괄호 안은 비율과 95% 구간이다.",
    ]
    for name, group in _GROUPS.items():
        parts.append(_recall_table(name, "공시", ((group(row), row["found"]) for row in rows)))
    amounts = (
        (pattern, [found])
        for row in rows
        for pattern, found in zip(row["patterns"], row["found"], strict=True)
    )
    parts.append(_recall_table("금액마다의 유형", "바뀐 금액", amounts))
    parts += [_outcome_table(rows), _sum_table(rows)]
    parts += [_precision_table(rows), _coverage_text(rows)]
    return parts


def _recall_table(name: str, unit: str, results: Iterable[tuple[str, Sequence[str | None]]]) -> str:
    grouped: dict[str, list[Sequence[str | None]]] = defaultdict(list)
    for key, found in results:
        grouped[key].append(found)
    lines = [
        f"| {name} | {unit} | 오류 | 불일치 가능성까지 | 검토 필요까지 |",
        "|---|---:|---|---|---|",
    ]
    total = [found for many in grouped.values() for found in many]
    order = sorted(grouped.items(), key=lambda item: (-len(item[1]), item[0]))
    for key, many in [*order, ("모두", total)]:
        cells = [
            rate(sum(any(v in FLAGGED[:level] for v in found) for found in many), len(many))
            for level in range(1, len(FLAGGED) + 1)
        ]
        lines.append(f"| {key} | {len(many):,} | {' | '.join(cells)} |")
    return "\n".join(lines)


def _outcome_table(rows: Sequence[Mapping[str, Any]]) -> str:
    counts = Counter(row["outcome"] for row in rows)
    lines = ["| 결과 | 공시 |", "|---|---|"]
    lines += [f"| {name} | {rate(counts[name], len(rows))} |" for name in Outcome if counts[name]]
    return "\n".join(lines)


def _sum_table(rows: Sequence[Mapping[str, Any]]) -> str:
    sums = [item for row in rows for item in row["sums"]]
    lines = [
        "| 합계 불일치의 원인 | 지적 | 그중 고친 금액을 가리킴 | 공시 |",
        "|---|---:|---:|---:|",
    ]
    for name, count in Counter(item["handled"] for item in sums).most_common():
        corrected = sum(bool(i["corrected"]) for i in sums if i["handled"] == name)
        filings = sum(any(i["handled"] == name for i in row["sums"]) for row in rows)
        lines.append(f"| {name} | {count:,} | {corrected:,} | {filings:,} |")
    return "\n".join(lines)


def _precision_table(rows: Sequence[Mapping[str, Any]]) -> str:
    lines = [
        "나머지 지적이 모두 틀린 것은 아니다. 회사가 고치지 않은 오류일 수 있어 정밀도의 "
        "아래쪽 한계로만 읽는다.",
        "",
        "| 판정 | 지적 | 고친 금액을 가리킴 |",
        "|---|---:|---|",
    ]
    for verdict in FLAGGED:
        count = sum(row["flagged"][verdict]["all"] for row in rows)
        hits = sum(row["flagged"][verdict]["on_target"] for row in rows)
        lines.append(f"| {verdict} | {count:,} | {rate(hits, count)} |")
    return "\n".join(lines)


def _coverage_text(rows: Sequence[Mapping[str, Any]]) -> str:
    read = [row for row in rows if not row["problem"]]
    if not read:
        return "검증한 공시가 없다."
    share = mean(len(row["rules_run"]) / row["rules"] for row in read)
    ran = Counter(rule for row in read for rule in row["rules_run"])
    listed = "\n".join(f"- {rule}: {count:,}건" for rule, count in ran.most_common())
    return (
        f"커버리지: 공시마다 규칙의 평균 {share:.0%}를 실제로 비교했다. "
        f"공시 1건의 검증 시간 중앙값 {median(row['seconds'] for row in read):.1f}초.\n\n{listed}"
    )


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--pairs", type=Path, required=True, help="바뀐 금액(pairs.jsonl)")
    parser.add_argument("--set", type=Path, required=True, help="평가할 공시(eval-set.json)")
    parser.add_argument("--raw", type=Path, required=True, help="xbrl/과 document/가 있는 폴더")
    parser.add_argument("--market", type=Path, help="상장사 크기 분포(eval.corrections.market)")
    parser.add_argument("--out", type=Path, required=True)
    options = parser.parse_args(arguments)
    wanted = {row["after"] for row in json.loads(options.set.read_text(encoding="utf-8"))}
    lines = options.pairs.read_text(encoding="utf-8").splitlines()
    pairs = [pair for pair in map(json.loads, lines) if pair["after"] in wanted]
    if len(pairs) != len(wanted):
        raise ValueError(f"평가할 공시 {len(wanted)}건 중 {len(pairs)}건만 바뀐 금액이 있다")
    with ProcessPoolExecutor() as pool:
        rows = list(pool.map(partial(score_pair, raw=options.raw), pairs))
    options.out.mkdir(parents=True, exist_ok=True)
    text = "".join(f"{json.dumps(row, ensure_ascii=False)}\n" for row in rows)
    (options.out / "rows.jsonl").write_text(text, encoding="utf-8")
    market = json.loads(options.market.read_text(encoding="utf-8")) if options.market else None
    (options.out / "report.md").write_text(report(rows, market), encoding="utf-8")
    print(report(rows, market))
    return 0


if __name__ == "__main__":
    sys.exit(main())
