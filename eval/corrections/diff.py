"""정정 전후 XBRL의 재무제표 본문 금액을 비교해 무엇이 어떻게 바뀌었는지 나눈다.

바뀐 금액의 모양만 본다. 왜 바뀌었는지는 정정사유(notice.py)에 있다.
"""

import re
import zipfile
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from pathlib import Path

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
    MOVED = "다른 항목·열로 이동"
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

    @property
    def has_changed_amount(self) -> bool:
        """이미 적은 금액을 고친 것이 하나라도 있는지. 추가·삭제만 있으면 아니다."""
        structural = {Pattern.ADDED, Pattern.REMOVED}
        return any(change.pattern not in structural for change in self.changes)


def compare_reports(before: Path, after: Path) -> PairDiff:
    old, new = load_report(before), load_report(after)
    statements = _statement_concepts(before)
    for concept, codes in _statement_concepts(after).items():
        statements.setdefault(concept, set()).update(codes)
    labels = {_current(name): label for name, label in (old.labels | new.labels).items()}
    return _compare(_amounts(old, statements), _amounts(new, statements), statements, labels)


def _statement_concepts(path: Path) -> dict[str, set[str]]:
    """표시 링크베이스에서 항목이 어느 재무제표에 놓였는지 읽는다."""
    found: dict[str, set[str]] = defaultdict(set)
    with zipfile.ZipFile(path) as archive:
        names = [
            name
            for name in archive.namelist()
            if name.endswith("_pre.xml") or re.split(r"[\\/]", name)[-1].startswith("pre_ifrs_for_")
        ]
        if len(names) != 1:
            raise XbrlFormatError(f"표시 링크베이스가 하나가 아니다: {names}")
        parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
        root = etree.fromstring(archive.read(names[0]), parser)
    for link in root.iterfind(f"{{{LINK}}}presentationLink"):
        if match := _STATEMENT_ROLE.search(required(link, f"{{{XLINK}}}role")):
            for concept in locators(link).values():
                found[_current(concept)].add(match[1])
    return dict(found)


def _amounts(report: XbrlReport, statements: Mapping[str, set[str]]) -> dict[FactKey, Fact]:
    amounts: dict[FactKey, Fact] = {}
    for fact in report.facts:
        dimensions = fact.context.dimensions
        if (
            fact.value is not None
            and _current(fact.concept) in statements
            and all(_STATEMENT_AXES.fullmatch(axis) for axis, _ in dimensions)
        ):
            members = frozenset((_current(axis), _current(name)) for axis, name in dimensions)
            key = (_current(fact.concept), fact.context.period, members, fact.unit)
            amounts.setdefault(key, fact)
    return amounts


def _current(concept: str) -> str:
    """2018 사업연도까지 쓰던 접두어 ifrs를 지금의 ifrs-full로 맞춘다.

    몇 해 뒤에 정정하면 새 접두어로 바뀌는데, 이는 금액이나 항목을 고친 것이 아니다.
    """
    return re.sub(r"^ifrs_", "ifrs-full_", concept)


def _compare(
    old: Mapping[FactKey, Fact],
    new: Mapping[FactKey, Fact],
    statements: Mapping[str, set[str]],
    labels: Mapping[str, str],
) -> PairDiff:
    differing = [
        key for key in dict.fromkeys([*old, *new]) if _value(old.get(key)) != _value(new.get(key))
    ]
    # 0을 새로 적거나 지운 것은 금액이 달라진 것이 아니다.
    differing = [k for k in differing if _value(old.get(k)) or _value(new.get(k))]
    # 한 자리에서 사라진 금액이 다른 자리에 나타나면 자리를 옮긴 것이다.
    moved = _values(old, differing) & _values(new, differing)
    changes = tuple(
        Change(
            concept=key[0],
            label=labels.get(key[0], key[0]),
            statements=tuple(STATEMENT_NAMES[c] for c in sorted(statements[key[0]])),
            period=key[1],
            dimensions=key[2],
            before=_value(old.get(key)),
            after=_value(new.get(key)),
            pattern=_pattern(old.get(key), new.get(key), moved),
        )
        for key in differing
    )
    return PairDiff(changes, len(old.keys() & new.keys()))


def _values(amounts: Mapping[FactKey, Fact], keys: Iterable[FactKey]) -> set[Decimal]:
    return {value for key in keys if (value := _value(amounts.get(key)))}


def _value(fact: Fact | None) -> Decimal | None:
    return fact.value if fact is not None else None


def _pattern(old: Fact | None, new: Fact | None, moved: set[Decimal]) -> Pattern:
    before, after = _value(old), _value(new)
    if before and after and before == -after:
        return Pattern.SIGN
    if before in moved or after in moved:
        return Pattern.MOVED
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
