"""주석 표의 자리를 재무제표 줄과 잇는 문제의 재료를 실제 공시에서 모은다.

질문은 서비스와 같은 함수(worker/harness/mapping.py의 note_question)로 만들고, 물을 자리도 서비스와
같은 방법으로 고른다. 정답은 금액과 이름을 함께 본다.

- 짝이 있음: 당기와 전기 금액이 모두 같은 줄이 재무제표에 하나뿐이고, 표의 합계나 하나뿐인 세부
  줄이거나, 여러 회사에서 그 이름끼리 금액이 같거나 이름이 비슷하다.
- 해당 없음: 한 기간의 금액만 우연히 같고, 재무제표의 어느 줄과도 같은 항목으로 볼 수 없다.
- 그 사이의 것은 정답을 확인할 수 없어 쓰지 않는다.
"""

import random
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from difflib import SequenceMatcher
from itertools import zip_longest
from pathlib import Path

from training.mapping import Kind, MappingProblem, closest
from worker.harness.mapping import Question, note_question
from worker.harness.note_link import STATEMENTS
from worker.parsing.body import Statement
from worker.parsing.model import Scope
from worker.parsing.notes import load_notes
from worker.parsing.statements import FilingStatements, PrintedRow
from worker.verifier.note_amount import normalize, read_amounts
from worker.verifier.note_link import YEARS, NoteSpot, note_spots, spots_to_ask
from worker.verifier.pairing import cell_at, is_unreadable

# 많으면 질문이 길어진다.
MAX_CANDIDATES = 60
_LIKE = 0.5
_UNLIKE = 0.4
# 이름 두 개가 함께 있는 회사가 이보다 적으면 비율을 믿지 않는다.
_FEWEST_CORPS = 3
_SAME_ITEM = 0.6
_OTHER_ITEM = 0.1

_TERM = re.compile(r"비유동성?|유동성?|장기|단기")
_CURRENT_NAME = re.compile(r"비?유동성?(?:항목|부분|분|자산|부채)?")
_CURRENT_PORTION = re.compile(r"유동성|대체|이내")
# 표 하나의 합계가 되기 어려운 줄.
_GRAND_TOTAL = re.compile(r"비?유동(?:자산|부채)|.*총계")
# 한 해 동안 생긴 금액과 기말에 남은 금액.
_FLOW = re.compile(r"(?:이익|손실|수익|비용|차익|차손)$")
_HELD = re.compile(r"자산|부채")
# 이름이 비슷해도 한쪽에만 있으면 다른 항목인 말.
_OPPOSITES = tuple(
    (re.compile(one), re.compile(other))
    for one, other in (
        ("자산", "부채"),
        ("비유동|장기", "(?<!비)유동|단기"),
        ("비지배", "(?<!비)지배"),
        ("당기손익", "기타포괄손익"),
        ("수익|이익", "비용|원가"),
        ("취득", "처분|상각"),
        ("채권", "채무"),
    )
)

# 짝이 없는 문제의 비율과, 그 가운데 짝을 빼지 않고 실제로 없던 문제의 최대 비율. 서비스에서 물을
# 자리의 표본을 읽어 보니 셋 중 하나쯤이 짝이 없었다. 틀린 줄을 잇는 것이 놓치는 것보다 나빠
# 학습에는 조금 더 넣는다(docs/mapping-problems.md).
_NONE_SHARE = 0.4
_REAL_NONE = 0.6
_SERVICE_NONE_SHARE = 0.3
# 이름이 가장 비슷한 후보를 고르기만 해도 맞는 문제의 최대 비율.
_EASY_SHARE = 0.4
# 같은 이름의 짝이 문제를 채우지 않게 한다.
_SAME_NAMES = 10
# 표의 합계 줄은 이름이 모두 비어 있고 표의 설명이 서로 다르다.
_SAME_TOTALS = 40

type _Key = tuple[str, ...]


@dataclass(frozen=True, slots=True)
class NoteCase:
    """금액이 재무제표의 어느 줄과 같은 주석 표의 한 자리."""

    scope: Scope
    statement: Statement
    question: Question
    # 합계 같은 말을 뺀 줄과 열의 이름. 회사 사이에서 같은 이름인지 볼 때 쓴다.
    names: _Key
    # 후보의 이름과, 두 기간 금액이 모두 같은 후보. 한 기간만 같으면 None이다.
    labels: tuple[str, ...]
    match: int | None
    # 서비스가 실제로 물을 자리인지.
    is_asked: bool
    # 표에 금액이 있는 세부 줄이 이것뿐인지.
    is_whole: bool

    def without_match(self) -> Question:
        """짝이 되는 줄이 처음부터 없던 표처럼 만든다."""
        gone = self.match
        if gone is None:
            return self.question
        places = list(self.question.candidates)
        removed = places.pop(gone)
        for i, place in enumerate(places):
            if place.above == removed.name:
                places[i] = place.model_copy(update={"above": removed.above})
        return self.question.model_copy(update={"candidates": tuple(places)})


@dataclass(frozen=True, slots=True)
class NoteFiling:
    corp: str
    rcept: str
    cases: tuple[NoteCase, ...]
    # 범위마다 주석에 나온 이름, 재무제표에 나온 이름, 두 기간 금액이 같은 이름의 짝.
    seen: tuple[tuple[frozenset[_Key], frozenset[str], frozenset[tuple[_Key, str]]], ...]


def load_cases(corp: str, rcept: str, path: Path, statements: FilingStatements) -> NoteFiling:
    ends = [c.period.end for rows in statements.rows.values() for r in rows for c in r.cells
            if c.period]  # fmt: skip
    if not ends:
        return NoteFiling(corp, rcept, (), ())
    notes, fiscal_end = load_notes(path), max(ends)
    cases: list[NoteCase] = []
    seen = []
    for scope in Scope:
        amounts = [a for t in notes.tables if t.scope is scope for a in read_amounts(t, fiscal_end)]
        spots = note_spots(amounts)
        rows = {
            (statement, i): (row.label, _amounts(row), _with_zeros(row))
            for statement in STATEMENTS
            for i, row in enumerate(statements.rows.get((statement, scope), ()))
            if any(cell.value for cell in row.cells)
        }
        hits = {
            spot.key: {
                key: len(years) for key, (_, _, a) in rows.items() if (years := spot.same_years(a))
            }
            for spot in spots
        }
        both = {
            (spot.names, normalize(rows[key][0]))
            for spot in spots
            for key, years in hits[spot.key].items()
            if years == YEARS
        }
        names = frozenset(normalize(label) for label, _, a in rows.values() if len(a) == YEARS)
        seen.append((frozenset(spot.names for spot in spots), names, frozenset(both)))

        linked = {
            key
            for spot in spots
            for key in hits[spot.key]
            if _is_linked_by_code(spot, normalize(rows[key][0]))
        }
        asked = {
            (spot.key, key[0])
            for key, (_, a, _) in rows.items()
            if key not in linked
            for spot in spots_to_ask(a, spots)
        }
        for spot in spots:
            found = hits[spot.key]
            full = [key for key, years in found.items() if years == YEARS]
            if not found or len(full) > 1 or linked & set(found):
                continue
            for statement in {key[0] for key in (full or found)}:
                own = [(key[1], label) for key, (label, *_) in rows.items() if key[0] is statement]
                if not 1 < len(own) <= MAX_CANDIDATES:
                    continue
                labels = [r.label for r in statements.rows[statement, scope]]
                offered = [i for i, _ in own]
                question = note_question(spot, fiscal_end, scope, statement, labels, offered)
                cases.append(
                    NoteCase(
                        scope,
                        statement,
                        question,
                        spot.names,
                        tuple(label for _, label in own),
                        offered.index(full[0][1]) if full else None,
                        (spot.key, statement) in asked,
                        spot.is_whole,
                    )
                )
    return NoteFiling(corp, rcept, tuple(cases), tuple(seen))


def _amounts(row: PrintedRow) -> dict[int, Decimal]:
    cells = ((year, cell_at(row, year)) for year in range(YEARS))
    return {year: cell.value for year, cell in cells if cell and cell.value}


def _with_zeros(row: PrintedRow) -> dict[int, Decimal]:
    """빈칸은 0으로 본다. 읽지 못한 칸은 뺀다."""
    cells = ((year, cell_at(row, year)) for year in range(YEARS))
    return {y: c.value or Decimal(0) for y, c in cells if c and not is_unreadable(c)}


def _core(name: str) -> str:
    return _TERM.sub("", name)


def _is_linked_by_code(spot: NoteSpot, label: str) -> bool:
    """note-amount 규칙이 이름으로 이을 만한 자리. 규칙은 XBRL이 있어야 해서 이름만 흉내 낸다."""
    names = [name for name in spot.names if not _CURRENT_NAME.fullmatch(name)]
    if names:
        return len(names) == 1 and _core(names[0]) == _core(label)
    return _core(label) in normalize(f"{spot.table.heading} {spot.table.subject}")


class Rates:
    """두 이름이 함께 나온 회사 가운데 금액도 같았던 회사의 비율."""

    def __init__(self, filings: Iterable[NoteFiling]) -> None:
        filings = list(filings)
        labels = defaultdict(set)
        for filing in filings:
            for _, _, both in filing.seen:
                for key, label in both:
                    labels[key].add(label)
        self._same: dict[tuple[_Key, str], set[str]] = defaultdict(set)
        self._met: dict[tuple[_Key, str], set[str]] = defaultdict(set)
        for filing in filings:
            for keys, names, both in filing.seen:
                for pair in both:
                    self._same[pair].add(filing.corp)
                for key in keys & labels.keys():
                    for label in labels[key] & names:
                        self._met[key, label].add(filing.corp)

    def rate(self, key: _Key, label: str) -> float | None:
        met = len(self._met.get((key, label), ()))
        return len(self._same[key, label]) / met if met >= _FEWEST_CORPS else None


def is_match(case: NoteCase, rates: Rates) -> bool:
    """두 기간 금액이 같은 짝을 정답으로 믿을 수 있는지."""
    if case.match is None:
        return False
    label = normalize(case.labels[case.match])
    others = [normalize(other) for i, other in enumerate(case.labels) if i != case.match]
    if not label or label in others or _GRAND_TOTAL.fullmatch(label):
        return False
    item = case.question.item
    told = normalize(f"{' '.join(case.names)} {item.name} {case.question.column}")
    around = normalize(f"{told} {item.section} {item.above} {case.question.context}")
    # 유동과 비유동처럼 이름의 나머지가 같은 후보가 있는데 질문에 구분할 말이 없으면 풀 수 없다.
    if _core(label) in map(_core, others) and not _TERM.search(around):
        return False
    if _is_opposite(told, label):
        return False
    names = tuple(name for name in case.names if not _CURRENT_NAME.fullmatch(name))
    if any(map(_FLOW.search, names)) and _HELD.search(label) and not _FLOW.search(label):
        # 평가손실이 그 해에 생긴 부채와 금액이 같은 회사가 많아도 같은 항목이 아니다.
        return False
    if not names or case.is_whole:
        # 표 전체의 합계이거나 합계와 같은 줄이다. 무엇의 합계인지는 표의 설명이 말해 준다.
        return True
    rate = rates.rate(case.names, label)
    return _likeness(names, label) >= _LIKE if rate is None else rate >= _SAME_ITEM


def is_none(case: NoteCase, rates: Rates) -> bool:
    """재무제표에 같은 항목이 없다고 믿을 수 있는지. 합계 줄은 이름이 없어 판단하지 않는다."""
    names = tuple(name for name in case.names if not _CURRENT_NAME.fullmatch(name))
    if case.match is not None or not names:
        return False
    if any(_CURRENT_PORTION.search(name) for name in names):
        # `차감: 유동성대체분`은 이름이 달라도 유동성장기부채일 수 있다.
        return False
    for label in map(normalize, case.labels):
        rate = rates.rate(case.names, label)
        if rate is not None and rate > _OTHER_ITEM:
            return False
        if rate is None and _likeness(names, label) >= _UNLIKE:
            return False
    return True


def _is_opposite(told: str, label: str) -> bool:
    return any(
        (one.search(told) and other.search(label) and not one.search(label))
        or (other.search(told) and one.search(label) and not other.search(label))
        for one, other in _OPPOSITES
    )


def _likeness(names: Sequence[str], label: str) -> float:
    told = (*names, "".join(names))
    return max(SequenceMatcher(None, name, label).ratio() for name in told)


@dataclass(frozen=True, slots=True)
class _Chosen:
    filing: NoteFiling
    case: NoteCase

    @property
    def names(self) -> tuple[str, str]:
        match = self.case.match
        found = self.case.labels[match] if match is not None else ""
        return "".join(self.case.names), normalize(found)

    @property
    def answer(self) -> str | None:
        match = self.case.match
        return None if match is None else self.case.question.candidate_ids[match]


def note_problems(
    filings: Sequence[NoteFiling], count: int, *, as_service: bool = False
) -> list[MappingProblem]:
    """as_service면 서비스가 실제로 물을 자리만 쓰고, 쉬운 문제를 줄이거나 짝을 빼지 않는다."""
    rates = Rates(filings)
    found = [
        _Chosen(f, case) for f in filings for case in f.cases if case.is_asked or not as_service
    ]
    matched = _in_turn([one for one in found if is_match(one.case, rates)])
    absent = _in_turn([one for one in found if is_none(one.case, rates)])
    if as_service:
        absent = absent[: int(count * _SERVICE_NONE_SHARE)]
        return _numbered([*matched[: count - len(absent)], *absent], [])
    nones = int(count * _NONE_SHARE)
    absent = absent[: int(nones * _REAL_NONE)]
    easy = [one for one in matched if closest(one.case.question) == one.answer]
    hard = [one for one in matched if closest(one.case.question) != one.answer]
    wanted = count - len(absent)
    chosen = [*easy[: int(wanted * _EASY_SHARE)], *hard]
    chosen = chosen[:wanted]
    random.Random(0).shuffle(chosen)  # noqa: S311
    split = nones - len(absent)
    return _numbered([*chosen[split:], *absent], chosen[:split])


def _in_turn(found: Sequence[_Chosen]) -> list[_Chosen]:
    """회사마다 하나씩 돌아가며 고른다. 해가 바뀌어도 똑같은 질문은 한 번만 쓴다."""
    rng = random.Random(0)  # noqa: S311
    by_corp: dict[str, dict[Question, _Chosen]] = defaultdict(dict)
    for one in found:
        by_corp[one.filing.corp][one.case.question] = one
    corps = [list(own.values()) for own in by_corp.values()]
    rng.shuffle(corps)
    for own in corps:
        rng.shuffle(own)
    used: Counter[tuple[str, str]] = Counter()
    kept = []
    for turn in zip_longest(*corps):
        for one in turn:
            if one is not None and used[one.names] < (
                _SAME_NAMES if one.names[0] else _SAME_TOTALS
            ):
                used[one.names] += 1
                kept.append(one)
    return kept


def _numbered(kept: Sequence[_Chosen], removed: Sequence[_Chosen]) -> list[MappingProblem]:
    problems = []
    questions = [
        *((one, one.case.question, one.answer) for one in kept),
        *((one, one.case.without_match(), None) for one in removed),
    ]
    for number, (one, question, match) in enumerate(questions, start=1):
        size = len(question.candidates)
        problems.append(
            MappingProblem(
                id=f"map-note-{one.filing.rcept}-{number}-c{size}",
                corp_code=one.filing.corp,
                rcept_no=one.filing.rcept,
                kind=Kind.NOTE,
                question=question,
                match=match,
            )
        )
    return problems
