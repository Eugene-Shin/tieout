"""실제 공시의 금액 하나를 바꿔, 합계 표로는 물을 수 없는 오류를 규칙이 찾는지 잰다.

    uv run python -m eval.synthetic.filings --sample 회사.json --raw data/raw/opendart \\
        --kisa kisa.xlsx --out data/eval/synthetic/filings --each 100

| 유형 | 심는 방법 | 찾아야 하는 규칙 |
|---|---|---|
| 소계 갱신 누락 | 합계가 맞던 세부 금액 하나를 바꾸고 합계는 둔다 | xbrl-calculation-linkbase |
| 본문·주석 불일치(본문만 고침) | 주석에도 있는 본문 금액을 바꾸고 주석은 둔다 | note-amount |
| 본문·주석 불일치(주석 한 칸만 틀림) | 본문과 같은 금액의 주석 칸 하나를 바꾼다 | note-amount |
| 비율 재계산 누락 | 정보보호 투자액이나 인력을 바꾸고 비율은 둔다 | kisa-* |

바꾸기 전에는 맞던 자리만 고른다. 규칙이 이을 수 있는 자리만 고르지는 않으므로, 찾지 못한 것에는
규칙이 처음부터 비교하지 못하는 금액도 들어 있다. 금액은 1~50%만큼 바꾼다. 실제 오류의 크기를
따른 것이 아니라서 크기별로 나눠 적는다. 결과는 평가에만 쓰고 커밋하지 않는다.
"""

import argparse
import json
import random
import sys
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, replace
from decimal import Decimal
from enum import StrEnum
from functools import cache, partial
from math import exp, log
from pathlib import Path
from typing import Any

from eval.intervals import rate
from eval.synthetic.tables import excluded_corps
from worker.normalize.schema import normalize
from worker.normalize.taxonomy import Taxonomy, load_taxonomies
from worker.parsing.document import DocumentFormatError
from worker.parsing.kisa import (
    SECURITY_INVESTMENT,
    SECURITY_STAFF,
    SecurityDisclosure,
    load_disclosures,
)
from worker.parsing.model import Fact, Scope, XbrlReport
from worker.parsing.notes import FilingNotes, load_notes
from worker.parsing.xbrl import XbrlFormatError, load_report
from worker.verifier.calculation import statement_facts, verify_calculations
from worker.verifier.finding import Finding, Verdict
from worker.verifier.note_amount import verify_note_amounts
from worker.verifier.ratio import verify_ratios
from worker.verifier.rule import Check, Rule, Standard, load_rules

ROOT = Path(__file__).resolve().parents[2]
NOTE_RULE = "note-amount"
FLAGGED = (Verdict.ERROR, Verdict.POSSIBLE, Verdict.REVIEW)
_SMALLEST, _LARGEST = 0.01, 0.5
# 이보다 짧은 금액은 본문의 다른 금액과 우연히 같을 수 있다.
_MIN_DIGITS = 5
_SIZES = ((Decimal("0.05"), "5% 미만"), (Decimal("0.2"), "5~20%"))


class Kind(StrEnum):
    TOTAL = "소계 갱신 누락"
    STATEMENT = "본문·주석 불일치(본문만 고침)"
    NOTE = "본문·주석 불일치(주석 한 칸만 틀림)"
    RATIO = "비율 재계산 누락"


@dataclass(frozen=True, slots=True)
class Injected:
    kind: Kind
    rule: str
    place: str
    before: Decimal
    after: Decimal
    # 바꾼 금액을 지적한 가장 확실한 판정. 찾지 못했으면 None.
    verdict: Verdict | None


@cache
def _rules() -> tuple[Rule, ...]:
    return tuple(load_rules(ROOT))


@cache
def _taxonomies() -> tuple[Taxonomy, ...]:
    return tuple(load_taxonomies(ROOT))


def _rule(check: Check) -> Rule:
    # 문제를 만드는 공시는 모두 제1001호를 따른다.
    (found,) = (
        rule
        for rule in _rules()
        if rule.check is check and rule.standard is not Standard.KIFRS_1118
    )
    return found


def shifted(value: Decimal, unit: Decimal, rng: random.Random) -> Decimal | None:
    """1~50%만큼 키우거나 줄인 금액. 작은 차이와 큰 차이가 고르게 나오게 비율의 로그로 뽑는다."""
    share = Decimal(exp(rng.uniform(log(_SMALLEST), log(_LARGEST))))
    changed = value * (1 + share * rng.choice((1, -1)))
    result = (changed / unit).to_integral_value() * unit
    return None if result == value or not result else result


def change_total_item(report: XbrlReport, rng: random.Random) -> Injected | None:
    rule = _rule(Check.CALCULATION_LINKBASE)
    matched = [
        finding
        for finding in verify_calculations(report, rule)
        if finding.verdict is Verdict.CONSISTENT and len(finding.evidence) > 2
    ]
    if not matched:
        return None
    finding = rng.choice(matched)
    item = rng.choice(finding.evidence[1:])
    fact = next(fact for fact in report.facts if fact.location == item.location)
    after = shifted(item.value, _unit(fact), rng)
    if after is None:
        return None
    found = [
        f
        for f in verify_calculations(_with_amount(report, fact, after), rule)
        if any(e.concept == item.concept for e in f.evidence)
        and (f.scope, f.period) == (finding.scope, finding.period)
    ]
    place = f"{finding.scope} {finding.period} {item.label}"
    return Injected(Kind.TOTAL, rule.id, place, item.value, after, _surest(found))


type _Repeats = dict[tuple[Scope, Decimal], set[str]]


def _repeated(notes: FilingNotes) -> _Repeats:
    """본문에 적힌 금액의 크기와 그 금액을 적은 항목."""
    found: _Repeats = defaultdict(set)
    for (scope, concept), item in notes.printed.items():
        for size in item.amounts:
            if size.adjusted() + 1 >= _MIN_DIGITS:
                found[scope, size].add(concept)
    return found


def change_note(report: XbrlReport, notes: FilingNotes, rng: random.Random) -> Injected | None:
    """본문과 같은 금액이 적힌 주석 칸 하나만 바꾼다. 다른 주석에는 옳은 금액이 남을 수 있다."""
    repeats = _repeated(notes)
    places = [
        (table.scope, t, r, c)
        for t, table in enumerate(notes.tables)
        for r, row in enumerate(table.rows)
        for c, cell in enumerate(row.cells)
        if table.scope and cell.value and (table.scope, abs(cell.value)) in repeats
    ]
    if not places:
        return None
    scope, t, r, c = rng.choice(places)
    table = notes.tables[t]
    row, before = table.rows[r], table.rows[r].cells[c].value or Decimal(0)
    after = shifted(before, Decimal(1).scaleb(-(table.precision.digits or 0)), rng)
    if after is None:
        return None
    cells = _swapped(row.cells, c, replace(row.cells[c], value=after))
    rows = _swapped(table.rows, r, replace(row, cells=cells))
    changed = replace(notes, tables=_swapped(notes.tables, t, replace(table, rows=rows)))
    concepts = repeats[scope, abs(before)]
    verdict = _new_verdict((report, notes), (report, changed), scope, concepts)
    place = f"{scope} 주석 {table.number} {' '.join(row.labels)}"
    return Injected(Kind.NOTE, NOTE_RULE, place, before, after, verdict)


def change_statement(report: XbrlReport, notes: FilingNotes, rng: random.Random) -> Injected | None:
    """주석에도 적힌 본문 금액을 XBRL과 본문에서 함께 바꾼다. 주석은 모두 옛 금액으로 남는다."""
    in_notes = {
        (table.scope, abs(cell.value))
        for table in notes.tables
        for row in table.rows
        for cell in row.cells
        if cell.value
    }
    repeats = _repeated(notes)
    facts = [
        (scope, fact, fact.value)
        for scope in Scope
        for many in statement_facts(report, scope).values()
        for fact in many[:1]
        if fact.value
        and (scope, abs(fact.value)) in in_notes
        and fact.concept in repeats.get((scope, abs(fact.value)), ())
    ]
    if not facts:
        return None
    scope, fact, before = rng.choice(facts)
    after = shifted(before, _unit(fact), rng)
    if after is None:
        return None
    printed = notes.printed[scope, fact.concept]
    amounts = frozenset(abs(after) if size == abs(before) else size for size in printed.amounts)
    changed = replace(
        notes, printed={**notes.printed, (scope, fact.concept): replace(printed, amounts=amounts)}
    )
    verdict = _new_verdict(
        (report, notes), (_with_amount(report, fact, after), changed), scope, {fact.concept}
    )
    place = f"{scope} {fact.context.period} {report.label(fact.concept)}"
    return Injected(Kind.STATEMENT, NOTE_RULE, place, before, after, verdict)


type _Filing = tuple[XbrlReport, FilingNotes]


def _new_verdict(
    before: _Filing, after: _Filing, scope: Scope, concepts: Collection[str]
) -> Verdict | None:
    """바꾼 뒤에 새로 생긴 지적."""
    rule = _rule(Check.NOTE_AMOUNT)
    known = {_identity(f) for f in _flagged(verify_note_amounts(before[0], rule, before[1]))}
    return _surest(
        finding
        for finding in verify_note_amounts(after[0], rule, after[1])
        if finding.total_concept in concepts
        and finding.scope is scope
        and _identity(finding) not in known
    )


def _unit(fact: Fact) -> Decimal:
    digits = fact.precision.digits if fact.precision else None
    return Decimal(1).scaleb(-(digits or 0))


def _with_amount(report: XbrlReport, fact: Fact, value: Decimal) -> XbrlReport:
    """같은 금액을 여러 번 적은 공시가 있어 모두 바꾼다."""

    def key(other: Fact) -> tuple[object, ...]:
        return other.concept, other.context.period, other.context.dimensions, other.unit

    facts = (replace(f, value=value) if key(f) == key(fact) else f for f in report.facts)
    return replace(report, facts=tuple(facts))


def change_part(disclosure: SecurityDisclosure, rng: random.Random) -> list[Injected]:
    """투자액과 인력에서 하나씩. 바꾸기 전에 맞던 비율만 쓴다."""
    results = []
    for check, column, unit in (
        (Check.KISA_INVESTMENT_RATIO, SECURITY_INVESTMENT, Decimal(1)),
        (Check.KISA_STAFF_RATIO, SECURITY_STAFF, Decimal("0.1")),
    ):
        for rule in (rule for rule in _rules() if rule.check is check):
            # 해마다 쓰는 규칙이 달라, 유효기간에 드는 규칙 하나만 결과를 낸다.
            if [f.verdict for f in verify_ratios([disclosure], rule)] != [Verdict.CONSISTENT]:
                continue
            before = disclosure.values[column] or Decimal(0)
            after = shifted(before, unit, rng)
            if after is None:
                continue
            changed = replace(disclosure, values={**disclosure.values, column: after})
            verdict = _surest(verify_ratios([changed], rule))
            place = f"{disclosure.year}년 {disclosure.location.line}행 {column}"
            results.append(Injected(Kind.RATIO, rule.id, place, before, after, verdict))
    return results


def _swapped[T](items: Sequence[T], index: int, new: T) -> tuple[T, ...]:
    return (*items[:index], new, *items[index + 1 :])


def _identity(finding: Finding) -> tuple[object, ...]:
    return finding.scope, finding.period, finding.total_concept, finding.verdict


def _flagged(findings: Iterable[Finding]) -> list[Finding]:
    return [finding for finding in findings if finding.verdict in FLAGGED]


def _surest(findings: Iterable[Finding]) -> Verdict | None:
    return min((f.verdict for f in _flagged(findings)), key=FLAGGED.index, default=None)


# ── 실행 ──────────────────────────────────────────────────


def _filing(row: Mapping[str, Any], *, raw: Path) -> list[dict[str, Any]]:
    rng = random.Random(f"filing-{row['corp']}")  # noqa: S311
    path, body = raw / "xbrl" / f"{row['rcept']}_11011.zip", raw / "document"
    if not path.is_file():
        return []
    try:
        report = normalize(load_report(path), _taxonomies()).report
    except XbrlFormatError as error:
        print(f"건너뜀 {row['rcept']}: {error}", file=sys.stderr)
        return []
    found = [change_total_item(report, rng)]
    document = body / f"{row['rcept']}.zip"
    if document.is_file():
        try:
            notes = load_notes(document)
            found += [change_statement(report, notes, rng), change_note(report, notes, rng)]
        except DocumentFormatError as error:
            print(f"건너뜀 {row['rcept']} 본문: {error}", file=sys.stderr)
    return [_row(row["corp"], result) for result in found if result]


def _row(corp: str, result: Injected) -> dict[str, Any]:
    amounts = {"before": str(result.before), "after": str(result.after)}
    return {"corp": corp, **asdict(result), **amounts}


def report(rows: Sequence[Mapping[str, Any]]) -> str:
    levels = "오류 | 불일치 가능성까지 | 검토 필요까지"
    lines = ["# 공시에 심은 오류 채점", "", f"| 유형 | 문제 | {levels} |", "|---|---:|---|---|---|"]
    sized = [f"| 유형 | 바꾼 크기 | 문제 | {levels} |", "|---|---|---:|---|---|---|"]
    for kind in Kind:
        members = [row for row in rows if row["kind"] == kind]
        if members:
            lines.append(f"| {kind} | {_recall(members)} |")
        for size in (*(name for _, name in _SIZES), "20% 이상"):
            if some := [row for row in members if _size(row) == size]:
                sized.append(f"| {kind} | {size} | {_recall(some)} |")
    return "\n".join([*lines, "", *sized]) + "\n"


def _recall(rows: Sequence[Mapping[str, Any]]) -> str:
    counts = Counter(row["verdict"] for row in rows)
    hits = [sum(counts[v] for v in FLAGGED[:n]) for n in range(1, len(FLAGGED) + 1)]
    return " | ".join([str(len(rows)), *(rate(hit, len(rows)) for hit in hits)])


def _size(row: Mapping[str, Any]) -> str:
    share = abs(Decimal(row["after"]) / Decimal(row["before"]) - 1)
    return next((name for limit, name in _SIZES if share < limit), "20% 이상")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--sample", type=Path, required=True, help="회사와 접수번호 목록")
    parser.add_argument("--raw", type=Path, required=True, help="xbrl/과 document/가 있는 폴더")
    parser.add_argument("--kisa", type=Path, required=True, help="정보보호 공시 Excel")
    parser.add_argument("--exclude", type=Path, action="append", default=[], help="뺄 회사 목록")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--each", type=int, default=100, help="유형마다 만들 문제 수")
    args = parser.parse_args(argv)

    excluded = excluded_corps(args.exclude)
    listed = json.loads(args.sample.read_text(encoding="utf-8"))
    filings = sorted((r for r in listed if r["corp"] not in excluded), key=lambda r: r["corp"])
    rng = random.Random(0)  # noqa: S311
    rng.shuffle(filings)
    with ProcessPoolExecutor() as pool:
        many = pool.map(partial(_filing, raw=args.raw), filings, chunksize=4)
        rows = [row for found in many for row in found]
    disclosures = list(load_disclosures(args.kisa))
    rng.shuffle(disclosures)
    for disclosure in disclosures[: args.each * 2]:
        # 투자액과 인력이 번갈아 나오게 공시마다 하나만 쓴다.
        if results := change_part(disclosure, rng):
            rows.append(_row("", rng.choice(results)))
    chosen = [row for kind in Kind for row in [r for r in rows if r["kind"] == kind][: args.each]]
    args.out.mkdir(parents=True, exist_ok=True)
    text = "".join(f"{json.dumps(row, ensure_ascii=False)}\n" for row in chosen)
    (args.out / "rows.jsonl").write_text(text, encoding="utf-8")
    (args.out / "report.md").write_text(report(chosen), encoding="utf-8")
    print(report(chosen))
    return 0


if __name__ == "__main__":
    sys.exit(main())
