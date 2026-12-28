"""정정 전후 XBRL의 재무제표 본문 금액을 비교해 무엇이 어떻게 바뀌었는지 나눈다.

바뀐 금액의 모양만 본다. 왜 바뀌었는지는 정정사유(notice.py)에 있다.
"""

import re
import zipfile
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Self

from lxml import etree

from worker.parsing.linkbase import LINK, XLINK, locators, required
from worker.parsing.model import Fact, Period, XbrlReport
from worker.parsing.xbrl import XbrlFormatError, load_report

SCOPE_AXIS = "ifrs-full_ConsolidatedAndSeparateFinancialStatementsAxis"
# 자본변동표의 열. 옛 택사노미는 접두어가 ifrs다.
_STATEMENT_AXES = re.compile(
    r"ifrs(-full)?_(ConsolidatedAndSeparateFinancialStatements|ComponentsOfEquity)Axis"
)
# 재무상태표 D2, 손익계산서 D3, 포괄손익계산서 D4, 현금흐름표 D5, 자본변동표 D6. 주석은 D8이다.
_STATEMENT_ROLE = re.compile(r"role-D([2-6])\d{5}")
STATEMENT_NAMES = {
    "2": "재무상태표",
    "3": "손익계산서",
    "4": "포괄손익계산서",
    "5": "현금흐름표",
    "6": "자본변동표",
}


class Pattern(StrEnum):
    """바뀐 금액의 모양. 앞에 있는 것부터 맞춰 본다."""

    SIGN = "부호 반대"
    UNIT = "단위(1,000배·100만 배)"
    DIGITS = "자릿수(10배·100배 등)"
    PERIOD = "다른 기간의 금액을 적음"
    SCOPE = "연결·별도를 바꿔 적음"
    ITEM = "다른 항목에 적음"
    COLUMN = "자본변동표의 다른 열에 적음"
    TYPO = "숫자 한 글자"
    ROUNDING = "끝자리 차이"
    AMOUNT = "그 밖의 금액"
    ADDED = "빠진 금액 추가"
    REMOVED = "금액 삭제"


type FactKey = tuple[str, Period, frozenset[tuple[str, str]], str]


@dataclass(frozen=True, slots=True)
class Change:
    concept: str
    label: str
    statements: tuple[str, ...]
    period: Period
    dimensions: frozenset[tuple[str, str]]
    before: Decimal | None
    after: Decimal | None
    pattern: Pattern


@dataclass(frozen=True, slots=True)
class PairDiff:
    changes: tuple[Change, ...]
    # 두 공시에 모두 있어 비교한 금액의 수.
    compared: int
    # 합계는 같은데 더하는 항목이나 더하고 빼는 방향을 고친 계산식의 수.
    formulas: int
    # 고친 뒤의 가장 최근 자산총계. 연결이 있으면 연결이다. 고치기 전 값은 틀렸을 수 있다.
    assets: Decimal | None

    @property
    def has_changed_amount(self) -> bool:
        """이미 적은 금액을 고친 것이 하나라도 있는지. 추가·삭제만 있으면 아니다."""
        structural = {Pattern.ADDED, Pattern.REMOVED}
        return any(change.pattern not in structural for change in self.changes)


def compare_reports(before: Path, after: Path) -> PairDiff:
    old, new = load_report(before), load_report(after)
    statements: dict[str, set[str]] = defaultdict(set)
    for path, report in ((before, old), (after, new)):
        for concept, codes in _statement_concepts(path, report).items():
            statements[concept].update(codes)
    labels = {current_name(name): label for name, label in (old.labels | new.labels).items()}
    amounts = _amounts(old, statements), _amounts(new, statements)
    return PairDiff(
        _changes(*amounts, statements, labels),
        compared=len(amounts[0].keys() & amounts[1].keys()),
        formulas=_changed_formulas(old, new),
        assets=_total_assets(amounts[1]),
    )


def _changed_formulas(old: XbrlReport, new: XbrlReport) -> int:
    before, after = (
        {
            (relation.role_uri.rpartition("role-")[2], current_name(relation.total)): {
                (current_name(item.concept), item.weight) for item in relation.items
            }
            for relation in report.relations
        }
        for report in (old, new)
    )
    return sum(before[key] != after[key] for key in before.keys() & after.keys())


def _total_assets(amounts: Mapping[FactKey, Fact]) -> Decimal | None:
    found = [
        (key[1].end, not any(name.endswith("_SeparateMember") for _, name in key[2]), fact.value)
        for key, fact in amounts.items()
        if key[0] == "ifrs-full_Assets" and fact.value is not None
    ]
    return max(found)[2] if found else None


def _statement_concepts(path: Path, report: XbrlReport) -> dict[str, set[str]]:
    """재무제표 본문에 놓인 항목과 그 재무제표. 어느 표인지 모르면 빈 집합이다."""
    found: dict[str, set[str]] = defaultdict(set)
    with zipfile.ZipFile(path) as archive:
        name, legacy = _presentation(archive)
        parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
        root = etree.fromstring(archive.read(name), parser)
    if legacy:
        # 2022 사업연도까지의 공시에는 주석 금액이 없다. 표시 링크베이스는 기본 양식에서
        # 바꾼 것만 적어 놓아, 거기에 없는 항목도 재무제표 본문에 있다.
        for fact in report.facts:
            found[current_name(fact.concept)]
        for relation in report.relations:
            if match := _STATEMENT_ROLE.search(relation.role_uri):
                for concept in (relation.total, *(item.concept for item in relation.items)):
                    found[current_name(concept)].add(match[1])
    for link in root.iterfind(f"{{{LINK}}}presentationLink"):
        if match := _STATEMENT_ROLE.search(required(link, f"{{{XLINK}}}role")):
            for concept in locators(link).values():
                found[current_name(concept)].add(match[1])
    return dict(found)


def _presentation(archive: zipfile.ZipFile) -> tuple[str, bool]:
    """표시 링크베이스의 파일 이름과, 2022 사업연도까지의 구조인지."""
    names = {
        name: re.split(r"[\\/]", name)[-1].startswith("pre_ifrs_for_")
        for name in archive.namelist()
    }
    found = [
        (name, legacy) for name, legacy in names.items() if legacy or name.endswith("_pre.xml")
    ]
    if len(found) != 1:
        raise XbrlFormatError(f"표시 링크베이스가 하나가 아니다: {[name for name, _ in found]}")
    return found[0]


def _amounts(report: XbrlReport, statements: Mapping[str, set[str]]) -> dict[FactKey, Fact]:
    amounts: dict[FactKey, Fact] = {}
    for fact in report.facts:
        dimensions = fact.context.dimensions
        if (
            fact.value is not None
            and current_name(fact.concept) in statements
            and all(_STATEMENT_AXES.fullmatch(axis) for axis, _ in dimensions)
        ):
            members = frozenset(
                (current_name(axis), current_name(name)) for axis, name in dimensions
            )
            key = (current_name(fact.concept), fact.context.period, members, fact.unit)
            amounts.setdefault(key, fact)
    return amounts


def current_name(concept: str) -> str:
    """2018 사업연도까지 쓰던 접두어 ifrs를 지금의 ifrs-full로 맞춘다.

    몇 해 뒤에 정정하면 새 접두어로 바뀌는데, 이는 금액이나 항목을 고친 것이 아니다.
    """
    return re.sub(r"^ifrs_", "ifrs-full_", concept)


def _changes(
    old: Mapping[FactKey, Fact],
    new: Mapping[FactKey, Fact],
    statements: Mapping[str, set[str]],
    labels: Mapping[str, str],
) -> tuple[Change, ...]:
    differing = [
        key for key in dict.fromkeys([*old, *new]) if _value(old.get(key)) != _value(new.get(key))
    ]
    # 0을 새로 적거나 지운 것은 금액이 달라진 것이 아니다.
    differing = [k for k in differing if _value(old.get(k)) or _value(new.get(k))]
    # 한 자리에서 사라진 금액이 다른 자리에 나타나면 자리를 옮긴 것이다.
    moves = _Moves.find(old, new, differing)
    return tuple(
        Change(
            concept=key[0],
            label=labels.get(key[0], key[0]),
            statements=tuple(STATEMENT_NAMES[c] for c in sorted(statements[key[0]])),
            period=key[1],
            dimensions=key[2],
            before=_value(old.get(key)),
            after=_value(new.get(key)),
            pattern=_pattern(key, old.get(key), new.get(key), moves),
        )
        for key in differing
    )


@dataclass(frozen=True, slots=True)
class _Moves:
    """금액 → 고친 뒤(before가 옮겨 간 곳)와 고치기 전(after가 옮겨 온 곳)의 자리."""

    old: Mapping[Decimal, list[FactKey]]
    new: Mapping[Decimal, list[FactKey]]
    differing: frozenset[FactKey]

    @classmethod
    def find(
        cls, old: Mapping[FactKey, Fact], new: Mapping[FactKey, Fact], differing: list[FactKey]
    ) -> Self:
        return cls(_places(old), _places(new), frozenset(differing))

    def pattern(
        self, key: FactKey, before: Decimal | None, after: Decimal | None
    ) -> Pattern | None:
        places = [
            *(self.new.get(before, ()) if before else ()),
            *(self.old.get(after, ()) if after else ()),
        ]
        kinds = {self._kind(key, place) for place in places if place != key}
        order = (Pattern.PERIOD, Pattern.SCOPE, Pattern.ITEM, Pattern.COLUMN)
        return next((pattern for pattern in order if pattern in kinds), None)

    def _kind(self, key: FactKey, place: FactKey) -> Pattern | None:
        concept, period, dimensions, _ = key
        same = concept == place[0], period == place[1], dimensions == place[2]
        if same == (True, False, True):
            return Pattern.PERIOD
        if same == (True, True, False) and _component(dimensions) == _component(place[2]):
            return Pattern.SCOPE
        if place not in self.differing:
            # 합계와 세부 항목처럼 원래 금액이 같은 자리가 많아, 함께 고친 자리만 본다.
            return None
        if same == (False, True, True):
            return Pattern.ITEM
        return Pattern.COLUMN if same == (True, True, False) else None


def _component(dimensions: frozenset[tuple[str, str]]) -> frozenset[tuple[str, str]]:
    return frozenset(pair for pair in dimensions if pair[0] != SCOPE_AXIS)


def _places(amounts: Mapping[FactKey, Fact]) -> dict[Decimal, list[FactKey]]:
    places: dict[Decimal, list[FactKey]] = defaultdict(list)
    for key, fact in amounts.items():
        if fact.value:
            places[fact.value].append(key)
    return places


def _value(fact: Fact | None) -> Decimal | None:
    return fact.value if fact is not None else None


def _pattern(key: FactKey, old: Fact | None, new: Fact | None, moves: _Moves) -> Pattern:
    before, after = _value(old), _value(new)
    if before and after and before == -after:
        return Pattern.SIGN
    if (moved := moves.pattern(key, before, after)) is not None:
        return moved
    if not before:
        return Pattern.ADDED
    if not after:
        return Pattern.REMOVED
    if (power := _power_of_ten(before, after)) is not None:
        return Pattern.UNIT if power % 3 == 0 else Pattern.DIGITS
    if _is_unit_cut(before, after):
        return Pattern.UNIT
    unit = _reporting_unit(old, new)
    if abs(before - after) <= unit:
        return Pattern.ROUNDING
    if _is_typo(before, after, unit):
        return Pattern.TYPO
    return Pattern.AMOUNT


def _power_of_ten(before: Decimal, after: Decimal) -> int | None:
    """값이 정확히 10의 거듭제곱 배로 바뀌었으면 그 지수. 부호는 함께 바뀌어도 된다."""
    large, small = sorted((abs(before), abs(after)), reverse=True)
    ratio = large / small
    power = ratio.adjusted()
    return power if power and ratio == Decimal(1).scaleb(power) else None


def _is_unit_cut(before: Decimal, after: Decimal) -> bool:
    """천원·백만원으로 줄여 적은 금액을 원으로 잘못 적은 것. 줄이면서 끝자리가 잘린다."""
    large, small = sorted((abs(before), abs(after)), reverse=True)
    return small >= 1000 and any(abs(large.scaleb(-power) - small) < 1 for power in (3, 6))


def _reporting_unit(old: Fact | None, new: Fact | None) -> Decimal:
    digits = [
        fact.precision.digits
        for fact in (old, new)
        if fact is not None and fact.precision is not None and fact.precision.digits is not None
    ]
    return Decimal(1).scaleb(-min(digits)) if digits else Decimal(1)


def _is_typo(before: Decimal, after: Decimal, unit: Decimal) -> bool:
    """한 글자를 바꾸거나, 이웃한 두 글자를 바꿔 적거나, 한 글자를 빼먹거나 더 적은 것."""
    left, right = (format(abs(value) / unit, "f").split(".")[0] for value in (before, after))
    if (before < 0) != (after < 0) or min(len(left), len(right)) < 3:
        return False
    if len(left) == len(right):
        differs = [i for i, (a, b) in enumerate(zip(left, right, strict=True)) if a != b]
        if len(differs) != 2 or differs[1] != differs[0] + 1:
            return len(differs) == 1
        first, second = differs
        return left[first] == right[second] and left[second] == right[first]
    short, long = sorted((left, right), key=len)
    return len(long) == len(short) + 1 and any(
        long[:i] + long[i + 1 :] == short for i in range(len(long))
    )
