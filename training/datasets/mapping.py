"""실제 공시에서 항목 매핑 문제를 만든다.

    uv run python -m training.datasets.mapping --train train.json --eval eval.json \\
        --raw document/ --out data/training/mapping

두 문서에서 당기와 전기 금액이 모두 같은 줄이 하나씩뿐이면 같은 항목으로 보고, 이름이 다른 것만
문제로 쓴다. 회사 사이에서 XBRL 항목 표시가 같은 줄은 쓰지 않는다. 같은 표시를 다른 범위에 붙이는
회사가 많기 때문이다(docs/mapping-problems.md). 실제 공시의 이름이 들어가므로 결과는 커밋하지
않는다.
"""

import argparse
import json
import random
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from functools import partial
from itertools import zip_longest
from pathlib import Path
from typing import Any

from training.mapping import Kind, MappingProblem, save_mapping
from worker.harness.mapping import Place, Question, audited_titles, places
from worker.parsing.audited import YEARS, AuditedRow, load_audited
from worker.parsing.body import Statement
from worker.parsing.model import Scope
from worker.parsing.notes import NoteTable, load_notes, read_period
from worker.parsing.statements import FilingStatements, PrintedRow, load_statements
from worker.verifier.pairing import cell_at, pair_rows, plain_name, same_amounts

ROOT = Path(__file__).resolve().parents[2]

# 많으면 질문이 길어진다. 짝을 빼도 후보가 하나는 남아야 한다.
MAX_CANDIDATES = 60
# 주석 문제에서 짝이 없는 문제의 비율(넷 중 하나).
_NONE_EVERY = 4
# 감사보고서 문제의 후보 수(최소, 최대)와 짝이 있는지. 서비스에서 물을 줄을 센 비율을 본떴다
# (docs/mapping-problems.md). 후보가 하나면 짝이 없는 일이 많아, 무조건 고르지 않게 넷 중 셋을
# "해당 없음"으로 둔다.
_SHAPES = (
    *((1, 1, has_match) for has_match in (True, False, False, False)),
    *((2, 3, has_match) for has_match in (True, False) * 3),
    *((4, 10, has_match) for has_match in (True, True, False) * 3),
    (11, MAX_CANDIDATES, False),
)
# 짝이 아닌 후보 가운데 하나를 찾을 줄과 가장 비슷한 이름으로 넣는 문제의 비율.
_NEAR_MISS = 1 / 3
# 이름이 가장 비슷한 후보를 고르기만 해도 맞는 문제의 최대 비율.
_EASY_SHARE = 0.4
# 이름이 이보다 덜 비슷한 짝은 회사 두 곳 이상에서 나와야 쓴다. 한 곳에만 있으면 그 회사가
# XBRL 항목을 잘못 고른 것일 수 있다.
_UNLIKE = 0.5
# 같은 이름의 짝이 문제를 채우지 않게 한다.
_SAME_NAMES = 10
_WORKERS = 4

_STATEMENTS = (Statement.FINANCIAL_POSITION, Statement.PROFIT_OR_LOSS)
# 이름만으로는 무엇의 합계인지 알 수 없는 주석 줄. 세부 항목 줄은 재무제표 항목과 금액이 같아도
# 항목 전체를 뜻하지 않는 일이 많아 쓰지 않는다.
_TOTAL = re.compile(r"(?:합|총|소)?계|총합계|합계액|총액|(?:순?장부|기말)(?:금액|가액)?|기말잔액")
_TERM = re.compile(r"비유동성?|유동성?|장기|단기")
# `<주석 27>`은 plain_name이 떼지 않는다. 이것만 다른 이름은 다른 이름으로 보지 않는다.
_NOTE_MARK = re.compile(r"<[^>]*>")
_LONGEST_CONTEXT = 120


class OverlapError(Exception):
    """학습과 평가에 같은 회사가 있다."""


@dataclass(frozen=True, slots=True)
class Pair:
    """이름은 다르고 금액이 같은 두 줄."""

    kind: Kind
    scope: Scope
    source: str
    target: str
    item: Place
    context: str
    # 상대 표의 모든 줄 이름과, 그중 후보로 내는 줄, 짝의 번호.
    labels: tuple[str, ...]
    offered: tuple[int, ...]
    match: int
    # 상대 표에서 코드가 짝을 찾지 못한 줄. 서비스에서는 이 줄만 후보가 된다.
    left: tuple[int, ...] = ()

    @property
    def names(self) -> tuple[str, str]:
        return self.item.name, self.labels[self.match]

    @property
    def match_place(self) -> Place:
        return places(self.labels)[self.match]

    def question(self, *, with_match: bool) -> Question:
        """짝을 뺄 때는 그 줄이 처음부터 없던 표처럼 만든다."""
        kept = [i for i in range(len(self.labels)) if with_match or i != self.match]
        found = dict(zip(kept, places([self.labels[i] for i in kept]), strict=True))
        return Question(
            scope=self.scope,
            source=self.source,
            target=self.target,
            item=self.item,
            candidates=tuple(found[i] for i in self.offered if i in found),
            context=self.context,
        )

    def narrowed(self, others: int, rng: random.Random) -> "Pair":
        """짝과, 짝이 아닌 후보를 others개만 남긴다. 코드가 실제로 잇지 못한 줄부터 넣는다."""
        taken = {plain_name(name) for name in self.names}
        # 짝과 이름이 같은 다른 줄은 짝을 뺐을 때 정답처럼 보인다.
        pool = [i for i in self.offered if plain_name(self.labels[i]) not in taken]
        rng.shuffle(pool)
        pool.sort(key=lambda i: i not in self.left)
        if rng.random() < _NEAR_MISS:
            pool.sort(key=lambda i: likeness(self.item.name, self.labels[i]), reverse=True)
            pool[1:] = sorted(pool[1:], key=lambda i: i not in self.left)
        return replace(self, offered=tuple(sorted((*pool[:others], self.match))))


@dataclass(frozen=True, slots=True)
class _Found:
    corp: str
    rcept: str
    pair: Pair


def find_pairs(path: Path) -> tuple[Pair, ...]:
    """공시 하나에서 정답을 믿을 수 있는 짝을 모두 찾는다."""
    statements = load_statements(path)
    return tuple(
        pair
        for pair in (*_audited_pairs(path, statements), *_note_pairs(path, statements))
        if _is_usable(pair)
    )


def _audited_pairs(path: Path, statements: FilingStatements) -> Iterator[Pair]:
    others = load_audited(path).rows
    for (statement, scope), printed in statements.rows.items():
        audited = others.get((statement, scope), ())
        printed_names = [plain_name(row.label) for row in printed]
        audited_names = [plain_name(row.label) for row in audited]
        # 이름과 금액이 모두 같은 줄은 코드가 잇는다.
        offered = tuple(
            j
            for j, row in enumerate(audited)
            if any(cell and cell.value for cell in row.cells)
            and not any(
                name == audited_names[j] and same_amounts(mine, row)
                for name, mine in zip(printed_names, printed, strict=True)
            )
        )
        items = places([row.label for row in printed])
        source, target = audited_titles(statement)
        linked = set(pair_rows(printed, audited).values()) if audited else set()
        for i, j in _matches(printed, audited):
            # 상대 문서에 같은 이름의 줄이 따로 있으면 이름이 바뀌어 적힌 것일 수 있다.
            if printed_names[i] in audited_names or audited_names[j] in printed_names:
                continue
            yield Pair(
                kind=Kind.AUDITED,
                scope=scope,
                source=source,
                target=target,
                item=items[i],
                context="",
                labels=tuple(row.label for row in audited),
                offered=offered,
                match=j,
                left=tuple(k for k in offered if k not in linked),
            )


def _matches(
    printed: Sequence[PrintedRow], audited: Sequence[AuditedRow]
) -> Iterator[tuple[int, int]]:
    """당기와 전기 금액이 모두 같고, 양쪽 표에서 그런 줄이 하나씩뿐인 짝."""
    for i, row in enumerate(printed):
        found = [j for j, other in enumerate(audited) if same_amounts(row, other)]
        if (
            len(found) == 1
            and _has_both_years(row, audited[found[0]])
            and sum(same_amounts(mine, audited[found[0]]) for mine in printed) == 1
        ):
            yield i, found[0]


def _has_both_years(printed: PrintedRow, audited: AuditedRow) -> bool:
    cells = [cell_at(printed, year) for year in range(YEARS)]
    return all(cell and cell.value for cell in (*cells, *audited.cells))


def _note_pairs(path: Path, statements: FilingStatements) -> Iterator[Pair]:
    ends = [c.period.end for rows in statements.rows.values() for r in rows for c in r.cells
            if c.period]  # fmt: skip
    if not ends:
        return
    for table in load_notes(path).tables:
        columns = [
            [
                x
                for x, names in enumerate(table.columns)
                if any(
                    (period := read_period(name, max(ends)))
                    and period.years_ago == year
                    and not period.opening
                    for name in names
                )
            ]
            for year in range(YEARS)
        ]
        # 한 기간의 열이 여러 개면 어느 열이 재무제표 금액인지 알 수 없다.
        if any(len(found) != 1 for found in columns):
            continue
        yield from _table_pairs(table, [found[0] for found in columns], statements)


def _table_pairs(
    table: NoteTable, columns: Sequence[int], statements: FilingStatements
) -> Iterator[Pair]:
    scope = table.scope
    if scope is None:
        return
    tables = {statement: statements.rows.get((statement, scope), ()) for statement in _STATEMENTS}
    names = [next((text for text in reversed(row.labels) if text), "") for row in table.rows]
    items = places(names)
    for name, item, row in zip(names, items, table.rows, strict=True):
        cells = tuple(row.cells[x] for x in columns)
        # 천 단위 쉼표가 없는 작은 금액은 우연히 같을 수 있다.
        if not _TOTAL.fullmatch(plain_name(name)) or not all("," in cell.text for cell in cells):
            continue
        total = AuditedRow(name, cells, table.precision, row.line)
        found = [
            (statement, i)
            for statement, rows in tables.items()
            for i, printed in enumerate(rows)
            if same_amounts(printed, total)
        ]
        if len(found) != 1:
            continue
        ((statement, i),) = found
        rows = tables[statement]
        if not _has_both_years(rows[i], total):
            continue
        yield Pair(
            kind=Kind.NOTE,
            scope=scope,
            source=f"{scope} 주석의 표",
            target=f"보고서 본문의 {statement}",
            # 구역은 재무제표의 말이라 주석 줄에는 붙이지 않는다.
            item=item.model_copy(update={"section": ""}),
            context=_context(table),
            labels=tuple(row.label for row in rows),
            offered=tuple(j for j, r in enumerate(rows) if any(cell.value for cell in r.cells)),
            match=i,
        )


def _context(table: NoteTable) -> str:
    """표 바로 앞의 설명. 설명에 문단 전체가 붙은 공시가 있어 표에 가까운 뒷부분만 쓴다."""
    heading = table.heading[:40]
    subject = table.subject[-_LONGEST_CONTEXT:]
    return subject if heading in subject else f"{heading} / {subject}"


def _is_usable(pair: Pair) -> bool:
    if not all(plain_name(name) for name in pair.names) or pair.match not in pair.offered:
        return False
    if not 1 < len(pair.offered) <= MAX_CANDIDATES:
        return False
    if len({plain_name(_NOTE_MARK.sub("", name)) for name in pair.names}) == 1:
        return False
    match, item = pair.match_place, pair.item
    if item.section and match.section and item.section != match.section:
        return False
    if pair.question(with_match=True).candidates.count(match) > 1:
        return False
    # 유동과 비유동처럼 이름의 나머지가 같은 후보가 있는데 질문에 구분할 말이 없으면 풀 수 없다.
    told = item.section or _TERM.search(f"{item.name} {item.above} {pair.context}")
    core = _TERM.sub("", plain_name(match.name))
    alike = [i for i in pair.offered if _TERM.sub("", plain_name(pair.labels[i])) == core]
    return bool(told) or len(alike) == 1


def likeness(name: str, other: str) -> float:
    return SequenceMatcher(None, plain_name(name), plain_name(other)).ratio()


def closest(question: Question) -> str:
    """모델 없이 이름이 가장 비슷한 후보의 번호. 모델 점수와 견줄 기준으로 쓴다."""

    def rank(number: str) -> tuple[float, int]:
        name = plain_name(question.candidates[question.candidate_ids.index(number)].name)
        if not question.context:
            return likeness(question.item.name, name), 0
        # 주석의 합계 줄은 이름이 아니라 표의 설명이 항목을 알려 준다. 설명에 이름이 얼마나
        # 들어 있는지 보고, 같으면 긴 이름을 고른다.
        told = plain_name(question.context)
        shared = SequenceMatcher(None, told, name, autojunk=False).find_longest_match()
        return shared.size / max(len(name), 1), len(name)

    return max(question.candidate_ids, key=rank)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", type=Path, required=True, help="학습 회사와 접수번호 목록")
    parser.add_argument("--eval", type=Path, required=True, help="평가 회사와 접수번호 목록")
    parser.add_argument("--raw", type=Path, required=True, help="공시 원본 압축 파일 폴더")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "training" / "mapping")
    for name, default in (("train", (3000, 1000)), ("eval", (280, 120))):
        parser.add_argument(
            f"--{name}-count", type=int, nargs=2, default=default, help="감사보고서와 주석 문제 수"
        )
    args = parser.parse_args(argv)

    lists = {name: _rows(getattr(args, name)) for name in ("train", "eval")}
    corps = {name: {row["corp"] for row in rows} for name, rows in lists.items()}
    if shared := corps["train"] & corps["eval"]:
        raise OverlapError(f"학습과 평가에 함께 있는 회사 {len(shared)}곳")
    for name, rows in lists.items():
        with ProcessPoolExecutor(_WORKERS) as pool:
            filings = list(pool.map(partial(_filing, raw=args.raw), rows, chunksize=4))
        found = _corroborated([one for filing in filings for one in filing])
        problems: list[MappingProblem] = []
        for kind, count in zip(Kind, getattr(args, f"{name}_count"), strict=True):
            chosen = _choose([one for one in found if one.pair.kind is kind], count)
            problems += _problems(chosen, kind)
        random.Random(0).shuffle(problems)  # noqa: S311
        save_mapping(args.out / f"{name}.jsonl", problems)
        _report(name, found, problems)
    return 0


def _rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    return rows


def _filing(row: Mapping[str, Any], *, raw: Path) -> list[_Found]:
    corp, rcept = row["corp"], row["rcept"]
    try:
        pairs = find_pairs(raw / f"{rcept}.zip")
    except (ValueError, FileNotFoundError) as error:
        print(f"건너뜀 {rcept}: {error}", file=sys.stderr)
        return []
    return [_Found(corp, rcept, pair) for pair in pairs]


def _plain(pair: Pair) -> tuple[str, str]:
    mine, theirs = pair.names
    return plain_name(mine), plain_name(theirs)


def _corroborated(found: Sequence[_Found]) -> list[_Found]:
    corps: dict[tuple[str, str], set[str]] = defaultdict(set)
    for one in found:
        corps[_plain(one.pair)].add(one.corp)
    return [
        one
        for one in found
        if one.pair.kind is Kind.NOTE
        or likeness(*one.pair.names) >= _UNLIKE
        or len(corps[_plain(one.pair)]) > 1
    ]


def _answer(pair: Pair) -> str:
    return pair.question(with_match=True).candidate_ids[pair.offered.index(pair.match)]


def _is_easy(pair: Pair) -> bool:
    return closest(pair.question(with_match=True)) == _answer(pair)


def _choose(found: Sequence[_Found], count: int) -> list[_Found]:
    """회사마다 하나씩 돌아가며 고른다. 같은 이름의 짝과 쉬운 문제는 수를 제한한다."""
    by_corp: dict[str, list[_Found]] = defaultdict(list)
    for one in found:
        by_corp[one.corp].append(one)
    rng = random.Random(0)  # noqa: S311
    # 해가 바뀌어도 질문이 똑같은 회사가 있다.
    corps = [
        list({one.pair.question(with_match=True): one for one in own}.values())
        for own in by_corp.values()
    ]
    rng.shuffle(corps)
    for own in corps:
        rng.shuffle(own)
    used: Counter[tuple[str, str]] = Counter()
    hard: list[_Found] = []
    easy: list[_Found] = []
    for turn in zip_longest(*corps):
        for one in turn:
            if one is None or used[_plain(one.pair)] >= _SAME_NAMES:
                continue
            used[_plain(one.pair)] += 1
            (easy if _is_easy(one.pair) else hard).append(one)
    hard = hard[: count - int(count * _EASY_SHARE)]
    # 어려운 문제가 모자라면 쉬운 문제로 채우지 않고 전체를 줄인다.
    chosen = hard + easy[: int(len(hard) * _EASY_SHARE / (1 - _EASY_SHARE))]
    rng.shuffle(chosen)
    return chosen


def _problems(chosen: Sequence[_Found], kind: Kind) -> list[MappingProblem]:
    problems = []
    rng = random.Random(0)  # noqa: S311
    for number, one in enumerate(chosen, start=1):
        pair, has_match = one.pair, number % _NONE_EVERY != 0
        if kind is Kind.AUDITED:
            fewest, most, has_match = _SHAPES[number % len(_SHAPES)]
            pair = pair.narrowed(rng.randint(fewest, most) - has_match, rng)
        question = pair.question(with_match=has_match)
        if not question.candidates:
            continue
        problems.append(
            MappingProblem(
                id=f"map-{kind.name.lower()}-{one.rcept}-{number}-c{len(question.candidates)}",
                corp_code=one.corp,
                rcept_no=one.rcept,
                kind=kind,
                question=question,
                match=_answer(pair) if has_match else None,
            )
        )
    return problems


def _report(name: str, found: Sequence[_Found], problems: Sequence[MappingProblem]) -> None:
    corps = len({p.corp_code for p in problems})
    print(f"{name}: 회사 {corps}곳, 문제 {len(problems)}개")
    for kind in Kind:
        usable = sum(one.pair.kind is kind for one in found)
        own = [p for p in problems if p.kind is kind]
        paired = [p for p in own if p.match]
        right = sum(closest(p.question) == p.match for p in paired)
        print(
            f"  {kind}: 찾은 짝 {usable}개, 문제 {len(own)}개"
            f"(해당 없음 {len(own) - len(paired)}개), "
            f"이름이 가장 비슷한 후보를 고르면 {right}/{len(paired)} 맞음"
        )
        for fewest, most in ((1, 1), (2, 3), (4, MAX_CANDIDATES)):
            sized = [p for p in own if fewest <= len(p.question.candidates) <= most]
            none = sum(p.match is None for p in sized)
            print(f"    후보 {fewest}~{most}개: {len(sized)}개(해당 없음 {none}개)")


if __name__ == "__main__":
    sys.exit(main())
