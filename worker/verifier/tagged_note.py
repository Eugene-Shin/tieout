"""상세 태깅된 주석의 세부 금액을 더해 본문 금액과 비교한다.

상세 태깅에서는 주석의 합계와 본문 금액이 같은 XBRL 값 하나라, 둘을 비교하면 늘 같다. 그래서
주석 표의 세부 금액을 직접 더한다. 무엇을 더할지는 회사가 정의 링크베이스에 적은 계층을 따른다.

계층은 합계와 세부의 관계를 적을 뿐 더하면 같다고 보장하지는 않는다. 한 해라도 더한 값이 본문과
맞는 표만 본문 항목의 내역으로 보고, 같은 표의 다른 해를 비교한다.
"""

import re
from collections import defaultdict
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from itertools import combinations

from worker.parsing.model import Fact, Period, Scope, TaggedTable, XbrlReport
from worker.verifier.calculation import MISMATCH_VERDICT, SCOPE_AXIS, SCOPE_MEMBERS, Amount
from worker.verifier.finding import Cause, Evidence, Finding, Recalculation, Verdict
from worker.verifier.interval import total
from worker.verifier.note_amount import (
    DISCONTINUED,
    StatementItem,
    no_items_reason,
    not_verifiable,
    statement_items,
    usable,
)
from worker.verifier.reconciliation_table import COMPONENTS_AXIS
from worker.verifier.rule import Rule

# DART 택사노미의 "공시금액". 본문 금액을 주석에 다시 적을 때 쓰는 구성요소라 혼자서 합계다.
REPORTED_AMOUNT = "dart_ReportedAmountMember"

# 이보다 앞선 해는 기초 잔액뿐이고, 없어진 종류의 금액이 빠져 있는 일이 많다.
_OLDEST_YEAR = 1

# 본문 항목이 나오지만 그 금액의 내역은 아닌 표. 현금흐름 주석(D851)은 한 해의 증감을, 만기분석은
# 이자까지 더한 앞으로 낼 돈을, 오류 수정과 회계정책 변경은 앞 해의 고치기 전후 금액을 적는다.
_NOT_A_BREAKDOWN = re.compile(r"\[D851|만기\s*분석|오류\s*수정|회계정책의?\s*변경")

# 공식 기준은 없다. 이만큼 작은 차이는 불일치로 지적하지 않고 사람이 보게 한다.
_ROUNDING_UNITS = 5

_ONE = Decimal(1)
_UNITS = (Decimal(1_000_000), Decimal(1000))

type _Dimensions = frozenset[tuple[str, str]]
# 이름 → 그 금액이 실린 항목과 차원.
type _Cells = Mapping[str, tuple[str, _Dimensions]]
type _Facts = Mapping[tuple[str, Period, _Dimensions], Sequence[Fact]]


@dataclass(frozen=True, slots=True)
class _Part:
    name: str
    amount: Amount

    @property
    def value(self) -> Decimal:
        return self.amount.value


@dataclass(frozen=True, slots=True)
class _Split:
    """주석 표 하나에서 본문 항목 하나를 나눈 한 해의 세부 금액."""

    table: TaggedTable
    # 구성요소로 나눴으면 그 축, 아래 줄 항목으로 나눴으면 빈 글자.
    axis: str
    parts: tuple[_Part, ...]
    cells: _Cells
    # 반올림이나 버림이 쌓일 수 있는 줄 수.
    lines: int

    @property
    def total(self) -> Decimal:
        return total(part.value for part in self.parts)

    @property
    def is_reported_amount(self) -> bool:
        return self.parts[0].name == REPORTED_AMOUNT

    @property
    def key(self) -> frozenset[tuple[str, Decimal]]:
        return frozenset((part.name, part.value) for part in self.parts)


def verify_tagged_notes(report: XbrlReport, rule: Rule) -> tuple[Finding, ...]:
    """재무상태표와 손익계산서의 항목마다, 주석에서 그 항목을 나눈 금액을 더해 비교한다."""
    findings: list[Finding] = []
    for scope in rule.applies_to.scopes:
        items = statement_items(report, scope, {})
        if not items:
            if reason := no_items_reason(report, scope):
                findings.append(not_verifiable(rule, scope, None, reason))
            continue
        fiscal_end = max(period.end for item in items for period, _ in item.amounts.values())
        if not rule.is_valid_on(fiscal_end):
            findings.append(not_verifiable(rule, scope, None, "규칙의 유효기간 밖"))
            continue
        notes = _Notes(report, rule, scope, items)
        for item in items:
            findings.extend(notes.verify(item))
    return tuple(findings)


class _Notes:
    """연결이나 별도 한쪽의 주석 금액."""

    def __init__(
        self, report: XbrlReport, rule: Rule, scope: Scope, items: Sequence[StatementItem]
    ) -> None:
        self._report = report
        self._rule = rule
        self._scope = scope
        self._items = items
        self._facts = _note_facts(report, scope)
        # 회사가 만든 항목은 잔액인데도 기간 금액으로 적혀 있곤 해서 끝나는 날만 본다.
        self._sizes: dict[date, list[Decimal]] = defaultdict(list)
        for (_, period, _), facts in self._facts.items():
            self._sizes[period.end] += [abs(fact.value) for fact in facts if fact.value]
        self._discontinued = {
            years
            for item in items
            if item.concept == DISCONTINUED
            for years, (_, amount) in item.amounts.items()
            if amount.value
        }

    def verify(self, item: StatementItem) -> list[Finding]:
        linked = [
            splits
            for table in self._report.note_tables
            if table.scope is self._scope
            and item.concept in table.items
            # 종전 금액과 새 금액을 함께 담은 표라 구성요소를 더할 수 없다.
            and COMPONENTS_AXIS not in table.defaults
            and not _NOT_A_BREAKDOWN.search(table.name)
            for splits in self._splits(item, table)
            if any(_links(item, years, split) for years, split in splits.items())
        ]
        findings: list[Finding] = []
        seen: set[tuple[int, object]] = set()
        for splits in linked:
            for years, split in sorted(splits.items()):
                # 나누는 방식이 달라도 더한 값이 같으면 같은 불일치다.
                key = split.key if _agrees(item, years, split) else split.total
                if (years, key) not in seen:
                    seen.add((years, key))
                    findings.append(self._compare(item, years, splits, linked))
        if not findings:
            reason = "더해서 본문 금액이 되는 세부 금액을 주석에서 찾지 못함"
            findings.append(not_verifiable(self._rule, self._scope, item, reason))
        return findings

    # ── 세부 금액 모으기 ──────────────────────────────────

    def _splits(self, item: StatementItem, table: TaggedTable) -> Iterator[dict[int, _Split]]:
        years = {n: period for n, (period, _) in item.amounts.items() if n <= _OLDEST_YEAR}
        rows = _below(table, item.concept)
        for column in self._columns(item, table):
            cells = {name: (name, column) for name in rows}
            yield self._split(item, table, "", item.concept, cells, years)
        for axis, default in table.defaults.items():
            if axis == SCOPE_AXIS:
                continue
            repeated = {REPORTED_AMOUNT: (item.concept, frozenset({(axis, REPORTED_AMOUNT)}))}
            whole = self._split(item, table, axis, "", repeated, years)
            if whole:
                yield whole
                continue
            members = _below(table, default)
            cells = {name: (item.concept, frozenset({(axis, name)})) for name in members}
            yield self._split(item, table, axis, default, cells, years)

    def _columns(self, item: StatementItem, table: TaggedTable) -> list[_Dimensions]:
        """세부 줄을 더하면 본문 금액이 되는 열. 다른 표의 금액이 섞이지 않게 열마다 따로 더한다."""
        columns: list[_Dimensions] = []
        for axis in table.defaults:
            for name in (table.defaults[axis], *_below(table, table.defaults[axis])):
                column = frozenset({(axis, name)})
                if axis != SCOPE_AXIS and (name == REPORTED_AMOUNT or self._is_whole(item, column)):
                    columns.append(column)
        rows = _below(table, item.concept)
        used = {
            dimensions
            for name, period, dimensions in self._facts
            if name in rows and any(period == p for p, _ in item.amounts.values())
        }
        # 구성요소가 붙은 열이 있으면 붙지 않은 금액은 다른 표의 것일 수 있다.
        return [column for column in columns if column in used] or [frozenset()]

    def _is_whole(self, item: StatementItem, column: _Dimensions) -> bool:
        """그 열의 합계가 본문 금액인지."""
        totals = [
            (reported, found)
            for period, reported in item.amounts.values()
            if (found := usable(self._facts.get((item.concept, period, column), ())))
        ]
        return bool(totals) and all(a.interval.overlaps(b.interval) for a, b in totals)

    def _split(
        self,
        item: StatementItem,
        table: TaggedTable,
        axis: str,
        root: str,
        cells: _Cells,
        years: Mapping[int, Period],
    ) -> dict[int, _Split]:
        splits: dict[int, _Split] = {}
        for n, period in years.items():
            amounts = self._amounts(cells, period)
            names = _top(table, root, amounts) if root else tuple(amounts)
            parts = tuple(_Part(name, amounts[name]) for name in names)
            if any(part.value for part in parts):
                lines = max(len(parts), self._lines(item.concept, period, table))
                splits[n] = _Split(table, axis, parts, cells, lines)
        return splits

    def _amounts(self, cells: _Cells, period: Period) -> dict[str, Amount]:
        return {
            name: amount
            for name, (concept, dimensions) in cells.items()
            if (amount := usable(self._facts.get((concept, period, dimensions), ())))
        }

    def _lines(self, concept: str, period: Period, table: TaggedTable) -> int:
        """표에 실린 그 항목의 칸 수와 다른 줄 수 가운데 큰 것.

        세부 금액이나 `공시금액`도 더 자세한 금액을 단위에 맞춰 반올림해 더한 값일 수 있다.
        """
        cells, rows = 0, set()
        for name, when, dimensions in self._facts:
            if when != period or not {axis for axis, _ in dimensions} <= set(table.defaults):
                continue
            if name == concept:
                cells += bool(dimensions)
            elif name in table.items:
                rows.add(name)
        return max(cells, len(rows))

    # ── 비교 ──────────────────────────────────────────────

    def _compare(
        self,
        item: StatementItem,
        years: int,
        splits: Mapping[int, _Split],
        linked: Sequence[Mapping[int, _Split]],
    ) -> Finding:
        split = splits[years]
        if _agrees(item, years, split):
            reason = "주석의 세부 금액을 더하면 본문 금액과 허용 오차 안에서 맞음"
            return self._finding(item, years, split, Verdict.CONSISTENT, reason, None)
        present = {part.name for part in split.parts}
        missing = {
            part.name
            for other in splits.values()
            for part in other.parts
            if part.value and part.name not in present
        }
        if missing:
            labels = tuple(sorted(self._label(name) for name in missing))
            reason = "다른 해에 있는 세부 항목이 이 해에는 주석에 없어 더할 수 없음"
            return self._finding(item, years, split, Verdict.NOT_VERIFIABLE, reason, None, labels)
        if flipped := self._flipped(item, years, split):
            reason = f"'{flipped}'의 부호를 반대로 하면 본문 금액과 맞음"
            verdict = MISMATCH_VERDICT[self._rule.tier]
            return self._finding(item, years, split, verdict, reason, Cause.SIGN)
        if doubt := self._doubt(item, years, splits, linked):
            reason = f"주석의 세부 금액을 더하면 본문 금액과 다름. {doubt}"
            return self._finding(item, years, split, Verdict.REVIEW, reason, Cause.COVERAGE)
        reason = "주석의 세부 금액을 더하면 다른 해에는 본문 금액과 맞는데 이 해에는 다름"
        verdict = MISMATCH_VERDICT[self._rule.tier]
        return self._finding(item, years, split, verdict, reason, Cause.AMOUNT)

    def _flipped(self, item: StatementItem, years: int, split: _Split) -> str:
        difference = _difference(item, years, split)
        for part in split.parts:
            if part.value and _is_within(total((difference, part.value * 2)), item, years, split):
                return self._label(part.name)
        return ""

    def _doubt(
        self,
        item: StatementItem,
        years: int,
        splits: Mapping[int, _Split],
        linked: Sequence[Mapping[int, _Split]],
    ) -> str:
        """불일치라고 보기 어려운 이유. 없으면 빈 글자."""
        split = splits[years]
        period, reported = item.amounts[years]
        difference = _difference(item, years, split)
        if abs(difference) <= _rounding(item, years, split):
            return "차이가 표시 단위의 몇 배 안이라 단수차이일 수 있음"
        if len(split.parts) > 1 and any(
            part.value and _is_within(total((reported.value, -part.value)), item, years, split)
            for part in split.parts
        ):
            return "세부 금액 하나가 본문 금액과 같아, 세부가 아닌 금액이 섞인 표로 보임"
        if any(
            years in other
            and other[years].axis == split.axis
            and _agrees(item, years, other[years])
            for other in linked
        ):
            return "같은 방식으로 나눈 다른 주석 표는 본문과 맞아, 이 표는 일부만 담았을 수 있음"
        if (
            not item.is_balance
            and years + 1 in splits
            and _is_within(total((difference, splits[years + 1].total)), item, years, split)
        ):
            return "앞 해의 금액을 더하면 맞아 누계를 적은 표로 보임"
        if any(
            _is_within(total((abs(difference), -size)), item, years, split)
            for size in self._sizes[period.end]
        ):
            return "차이와 같은 금액이 주석에 따로 있어 담은 범위가 다를 수 있음"
        if any(
            _is_within(total((abs(difference), -a, -b)), item, years, split)
            for a, b in combinations(self._other_rows(item, period, split), 2)
        ):
            return "차이가 같은 표에 있는 다른 두 줄의 합과 같아 담은 범위가 다를 수 있음"
        if self._has_wrong_subtotal(item, years, split):
            return "중간 합계 대신 그 아래 금액을 더하면 맞아 중간 합계만 잘못 입력된 것으로 보임"
        if self._agrees_within_a_column(item, years, split):
            return "다른 구분과 함께 적은 같은 세부 금액을 더하면 본문과 맞음"
        if self._is_before_netting(item, years, split):
            return "같은 표의 다른 잔액도 같은 금액만큼 달라 상계하기 전의 금액일 수 있음"
        if not item.is_balance and years in self._discontinued:
            return "중단영업이 있어 담은 범위가 다를 수 있음"
        return ""

    def _other_rows(self, item: StatementItem, period: Period, split: _Split) -> set[Decimal]:
        """같은 표에 있지만 더하지 않은 줄의 금액."""
        added = {item.concept, *(part.amount.fact.concept for part in split.parts)}
        return {
            abs(fact.value)
            for (name, when, dimensions), facts in self._facts.items()
            if name in split.table.items
            and name not in added
            and when.end == period.end
            and {axis for axis, _ in dimensions} <= set(split.table.defaults)
            for fact in facts
            if fact.value
        }

    def _has_wrong_subtotal(self, item: StatementItem, years: int, split: _Split) -> bool:
        amounts = self._amounts(split.cells, item.amounts[years][0])
        difference = _difference(item, years, split)
        for part in split.parts:
            details = [amounts[name].value for name in _top(split.table, part.name, amounts)]
            changed = total((difference, part.value, *(-value for value in details)))
            if details and _is_within(changed, item, years, split):
                return True
        return False

    def _agrees_within_a_column(self, item: StatementItem, years: int, split: _Split) -> bool:
        """축 두 개로 나눈 표에서, 다른 축의 구성요소 하나를 고른 열의 세부 금액이 본문과 맞는지."""
        defaults = split.table.defaults
        period = item.amounts[years][0]
        for axis in defaults.keys() - {split.axis, SCOPE_AXIS} if split.axis else ():
            for member in _below(split.table, defaults[axis]):
                cells = {
                    name: (concept, dimensions | {(axis, member)})
                    for name, (concept, dimensions) in split.cells.items()
                }
                column = self._split(
                    item, split.table, split.axis, defaults[split.axis], cells, {years: period}
                )
                if years in column and _links(item, years, column[years]):
                    return True
        return False

    def _is_before_netting(self, item: StatementItem, years: int, split: _Split) -> bool:
        difference = _difference(item, years, split)
        return item.is_balance and any(
            years in other
            and _is_within(
                total((difference, -_difference(balance, years, other[years]))), item, years, split
            )
            for balance in self._items
            if balance.is_balance
            and balance.concept != item.concept
            and balance.concept in split.table.items
            for other in self._splits(balance, split.table)
        )

    def _label(self, name: str) -> str:
        return self._report.label(name).removesuffix("[구성요소]").strip()

    def _finding(
        self,
        item: StatementItem,
        years: int,
        split: _Split,
        verdict: Verdict,
        reason: str,
        cause: Cause | None,
        missing: tuple[str, ...] = (),
    ) -> Finding:
        period, reported = item.amounts[years]
        names = [self._label(part.name) for part in split.parts]
        terms = " + ".join(
            f"{name} {part.value:,f}" for name, part in zip(names, split.parts, strict=True)
        )
        place = split.table.name.partition("|")[0].strip()
        return Finding(
            rule_id=self._rule.id,
            rule_version=self._rule.version,
            verdict=verdict,
            statement=f"본문과 주석 - {self._scope}",
            scope=self._scope,
            period=period,
            total_concept=item.concept,
            total_label=item.label,
            reason=reason,
            recalculation=None
            if verdict is Verdict.NOT_VERIFIABLE
            else Recalculation(
                reported=reported.value,
                computed=split.total,
                difference=_difference(item, years, split),
                tolerance=_tolerance(item, years, split),
                expression=f"주석 {place}: {terms} = {split.total:,f}",
            ),
            evidence=(
                Evidence(
                    item.concept, item.label, Decimal(1), reported.value, reported.fact.location
                ),
                *(
                    Evidence(
                        part.amount.fact.concept,
                        name,
                        Decimal(1),
                        part.value,
                        part.amount.fact.location,
                    )
                    for name, part in zip(names, split.parts, strict=True)
                ),
            ),
            missing=missing,
            cause=cause,
        )


def _below(table: TaggedTable, root: str) -> dict[str, None]:
    """root 아래의 모든 이름. 적힌 순서를 지킨다."""
    found: dict[str, None] = {}
    waiting = list(reversed(table.children.get(root, ())))
    while waiting:
        name = waiting.pop()
        if name not in found and name != root:
            found[name] = None
            waiting += reversed(table.children.get(name, ()))
    return found


def _top(table: TaggedTable, root: str, amounts: Collection[str]) -> tuple[str, ...]:
    """합계 바로 아래의 것. 금액이 없는 중간 단계는 그 아래의 것으로 대신한다."""
    top: list[str] = []
    seen = {root}
    waiting = list(reversed(table.children.get(root, ())))
    while waiting:
        name = waiting.pop()
        if name in seen:
            continue
        seen.add(name)
        if name in amounts:
            top.append(name)
        else:
            waiting += reversed(table.children.get(name, ()))
    return tuple(top)


def _note_facts(report: XbrlReport, scope: Scope) -> _Facts:
    """연결·별도 구분을 뺀 나머지 차원으로 찾는 원화 금액."""
    mine = (SCOPE_AXIS, SCOPE_MEMBERS[scope])
    facts: dict[tuple[str, Period, _Dimensions], list[Fact]] = defaultdict(list)
    for fact in report.facts:
        if mine in fact.context.dimensions and fact.unit == "KRW":
            rest = fact.context.dimensions - {mine}
            facts[fact.concept, fact.context.period, rest].append(fact)
    return facts


def _links(item: StatementItem, years: int, split: _Split) -> bool:
    """세부 금액이 하나뿐이면 그해에 전부가 한 종류였을 뿐일 수 있다."""
    is_split = sum(part.value != 0 for part in split.parts) > 1
    return (is_split or split.is_reported_amount) and _agrees(item, years, split)


def _agrees(item: StatementItem, years: int, split: _Split) -> bool:
    return _is_within(_difference(item, years, split), item, years, split)


def _difference(item: StatementItem, years: int, split: _Split) -> Decimal:
    return total((item.amounts[years][1].value, -split.total))


def _is_within(value: Decimal, item: StatementItem, years: int, split: _Split) -> bool:
    return abs(value) <= _tolerance(item, years, split)


def _tolerance(item: StatementItem, years: int, split: _Split) -> Decimal:
    """단위 아래를 버린 금액도 있어 줄마다 표시 단위 하나까지 달라질 수 있다."""
    return total(
        (_unit(item, years, split) * split.lines, item.amounts[years][1].interval.half_width)
    )


def _rounding(item: StatementItem, years: int, split: _Split) -> Decimal:
    """허용 오차는 넘지만 단수를 맞추다 생겼을 수 있는 차이. 천원 단위 금액이 섞인 표도 있다."""
    thousands = sum(part.value != 0 and part.value % 1000 == 0 for part in split.parts)
    return max(_unit(item, years, split) * _ROUNDING_UNITS, Decimal(1000 * thousands))


def _unit(item: StatementItem, years: int, split: _Split) -> Decimal:
    declared = max(part.amount.interval.half_width for part in split.parts) * 2
    # 천원이나 백만원 단위로 적고 정밀도는 원 단위로 선언한 공시가 있다.
    written = next((u for u in _UNITS if all(part.value % u == 0 for part in split.parts)), _ONE)
    body = item.amounts[years][1].interval.half_width * 2
    return max(declared, written, body)
