"""공시 본문 대조: XBRL에서 나온 불일치가 본문 표에도 있는지 본다.

XBRL 값만 잘못 입력된 공시가 많아, 사람이 읽는 본문 표에서도 두 금액이 다를 때만 불일치를
확정한다. 본문을 읽지 못하거나 다르게 설명할 수 있으면 확정하지 않는다. 판정을 올리지는 않는다.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from decimal import Decimal
from itertools import combinations

from worker.parsing.body import BodyRow, BodyTable, FilingBody, Statement
from worker.parsing.document import Cell
from worker.parsing.model import Period, Precision, Scope, SourceLocation
from worker.verifier.finding import Cause, Evidence, Finding, Verdict
from worker.verifier.interval import Interval, sum_intervals, total
from worker.verifier.rule import Link, Rule

_CLOSING_ROW = re.compile(r"(\d{4})\.(\d{2})\.(\d{2}) \(기말")
_OPENING_ROW = re.compile(r"\d{4}\.\d{2}\.\d{2} \(기초")
# 연결재무제표의 "연결이익잉여금" 같은 앞말도 뗀다.
# 주석 번호와 (결손금) 같은 괄호, 앞에 붙은 번호, 합계 표시는 같은 항목인지 가리는 데 쓰지 않는다.
_DECORATION = re.compile(r"\([^)]*\)|\s|^(?:[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+|[IVX]+|\d+)\.|^연결|(?:합계|총계|소계)$")

# 이미 공시한 기간의 금액을 나중에 고쳐 적었다고 밝히는 변동 내역의 이름.
_RESTATEMENT = re.compile(r"소급|재작성|회계정책|오류의?수정")

# 많이 더할수록 우연히 맞을 위험이 커진다.
_MAX_SPLIT_COLUMNS = 3


class _Unreadable(Exception):
    """본문에서 비교할 금액을 확실히 찾지 못했다. 메시지가 이유가 된다."""


@dataclass(frozen=True, slots=True)
class _Printed:
    """본문에 실린 금액 하나."""

    name: str
    label: str
    value: Decimal
    line: int


@dataclass(frozen=True, slots=True)
class _Side:
    """한 재무제표에서 찾은 비교 금액과, 같은 시점의 다른 항목 금액."""

    # 합계와 그 아래 항목의 이름이 같으면 여럿일 수 있다. XBRL 값과 같은 것이 맨 앞이다.
    candidates: tuple[_Printed, ...]
    others: tuple[_Printed, ...]
    precision: Precision

    @property
    def amount(self) -> _Printed:
        return self.candidates[0]

    def interval(self, amount: _Printed) -> Interval:
        return Interval.of(amount.value, self.precision)

    def shows(self, value: Decimal) -> bool:
        interval = self.interval(self.amount)
        return interval.low <= value <= interval.high

    def agrees_with(self, other: "_Side") -> bool:
        return any(
            self.interval(mine).overlaps(other.interval(theirs))
            for mine in self.candidates
            for theirs in other.candidates
        )


def confirm_with_body(finding: Finding, rule: Rule, link: Link, body: FilingBody | None) -> Finding:
    """본문으로 확정할 수 없는 "오류"를 "불일치 가능성"으로 낮추고 이유를 덧붙인다."""
    result = finding.recalculation
    if (
        not link.body_labels
        or result is None
        or finding.scope is None
        or finding.period is None
        or finding.verdict is Verdict.CONSISTENT
    ):
        return finding
    if body is None:
        return _doubt(finding, "공시 본문과 대조하지 않음")
    try:
        equity = _table(body, Statement.CHANGES_IN_EQUITY, finding.scope)
        position = _table(body, Statement.FINANCIAL_POSITION, finding.scope)
        block = _closing_block(equity, finding.period)
        left = _equity_side(equity, block[-1], rule, link, result.reported)
        right = _position_side(position, finding.period, rule, link, result.computed)
    except _Unreadable as problem:
        return _doubt(finding, f"공시 본문에서 확인하지 못함: {problem}")

    finding = replace(
        finding,
        evidence=(
            *finding.evidence,
            _evidence(finding.evidence[0], body, Statement.CHANGES_IN_EQUITY, left.amount),
            _evidence(finding.evidence[1], body, Statement.FINANCIAL_POSITION, right.amount),
        ),
    )
    if left.agrees_with(right):
        return _doubt(
            finding,
            "공시 본문의 두 금액은 같음. XBRL 값만 잘못 입력된 것일 수 있음",
            Cause.XBRL_VALUE,
        )
    if not (left.shows(result.reported) and right.shows(result.computed)):
        return _doubt(finding, "공시 본문의 두 금액도 다르지만 XBRL 값과 다름")
    if other := _misplaced(left, right):
        return _doubt(
            finding,
            f"공시 본문의 금액이 다른 재무제표의 {other} 금액과 같음. "
            "열이나 행의 이름이 잘못 붙은 것일 수 있음",
            Cause.LABEL,
        )
    if parts := _split_columns(left, right):
        return _doubt(
            finding,
            f"차이가 자본변동표의 {parts} 금액과 같음. "
            "재무상태표의 한 줄을 여러 열로 나눈 것일 수 있음",
            Cause.COVERAGE,
        )
    if row := _restatement(equity, block, left, right):
        return _doubt(
            finding,
            f"차이가 자본변동표의 뒤 기간에 적힌 {row.label} 금액과 같음. "
            "재무상태표만 소급 적용한 금액으로 다시 적은 것일 수 있음",
            Cause.COVERAGE,
        )
    if _is_rounding(equity, block, left, right):
        return _doubt(finding, "차이가 변동 내역의 반올림이 쌓인 범위 안임", Cause.COVERAGE)
    if finding.cause is Cause.SIGN:
        return _doubt(finding, "공시 본문에도 부호가 반대로 적혀 있음")
    return replace(finding, reason=f"{finding.reason}. 공시 본문에서도 두 금액이 다름")


def _doubt(finding: Finding, reason: str, cause: Cause | None = None) -> Finding:
    verdict = Verdict.POSSIBLE if finding.verdict is Verdict.ERROR else finding.verdict
    if cause is None or finding.cause is Cause.SIGN:
        # 부호만 다른 것은 그 자체로 원인이 분명하다.
        cause = finding.cause
    return replace(finding, verdict=verdict, reason=f"{finding.reason}. {reason}", cause=cause)


def _table(body: FilingBody, statement: Statement, scope: Scope) -> BodyTable:
    key = (statement, scope)
    if key in body.problems:
        raise _Unreadable(f"{scope} {statement}: {body.problems[key]}")
    if key not in body.tables:
        raise _Unreadable(f"{scope} {statement}를 찾지 못함")
    return body.tables[key]


def _closing_block(table: BodyTable, period: Period) -> list[BodyRow]:
    """기말 행까지 이어지는 한 기간의 행. 마지막이 기말 행이다."""
    blocks: list[list[BodyRow]] = []
    block: list[BodyRow] = []
    for row in table.rows:
        if _OPENING_ROW.match(row.label):
            block = []
        block.append(row)
        closing = _CLOSING_ROW.match(row.label)
        if closing and "-".join(closing.groups()) == str(period.end):
            blocks.append(block)
    if len(blocks) != 1:
        raise _Unreadable(f"자본변동표의 {period.end} 기말 행이 {len(blocks)}개임")
    return blocks[0]


def _equity_side(
    table: BodyTable, closing: BodyRow, rule: Rule, link: Link, reported: Decimal
) -> _Side:
    cells = [
        (f"{closing.label} {column}", column, cell, closing.line)
        for column, cell in zip(table.columns, closing.cells, strict=True)
    ]
    return _side(table, Statement.CHANGES_IN_EQUITY, cells, rule, link, reported)


def _position_side(
    table: BodyTable, period: Period, rule: Rule, link: Link, reported: Decimal
) -> _Side:
    at = [i for i, day in enumerate(table.column_dates) if day == period.end]
    if len(at) != 1:
        raise _Unreadable(f"재무상태표의 {period.end} 열이 {len(at)}개임")
    cells = [
        (f"{table.columns[at[0]]} {row.label}", row.label, row.cells[at[0]], row.line)
        for row in table.rows
    ]
    return _side(table, Statement.FINANCIAL_POSITION, cells, rule, link, reported)


def _side(
    table: BodyTable,
    statement: Statement,
    cells: list[tuple[str, str, Cell, int]],
    rule: Rule,
    link: Link,
    reported: Decimal,
) -> _Side:
    matched = [item for item in cells if _name(item[1], rule) == link.name]
    if not matched:
        raise _Unreadable(f"{statement}에 {link.body_labels[0]} 항목이 없음")
    if any(cell.value is None for _, _, cell, _ in matched):
        raise _Unreadable(f"{statement}의 {link.body_labels[0]} 금액을 읽을 수 없음")
    printed = [
        _Printed(_name(name, rule), label, cell.value, line)
        for label, name, cell, line in cells
        if cell.value is not None
    ]
    candidates = [item for item in printed if item.name == link.name]
    candidates.sort(key=lambda item: abs(total((item.value, -reported))))
    others = tuple(item for item in printed if item.name != link.name and item.value)
    return _Side(tuple(candidates), others, table.precision)


def _name(label: str, rule: Rule) -> str:
    """재무제표마다 다르게 적은 같은 항목을 한 이름으로 모은다."""
    plain = _plain(label)
    for link in rule.links:
        if plain in map(_plain, link.body_labels):
            return link.name
    return plain


def _plain(label: str) -> str:
    return _DECORATION.sub("", _DECORATION.sub("", label))


def _misplaced(left: _Side, right: _Side) -> str | None:
    """한쪽 금액이 다른 재무제표에서 다른 항목의 금액이면 그 항목 이름.

    그 항목이 제자리에도 같은 금액으로 있으면 이름이 아니라 금액이 잘못 적힌 것이다.
    """
    for side, opposite in ((left, right), (right, left)):
        for other in opposite.others:
            in_place = _values_of(other.name, side.others)
            if other.value == side.amount.value and other.value not in in_place:
                return other.label
    return None


def _split_columns(left: _Side, right: _Side) -> str | None:
    """재무상태표에 없는 열을 더하면 두 금액이 같아지는 경우 그 열의 이름."""
    known = {item.name for item in right.others}
    extra = [item for item in left.others if item.name not in known]
    target = right.interval(right.amount)
    for count in range(1, _MAX_SPLIT_COLUMNS + 1):
        for chosen in combinations(extra, count):
            parts = [left.interval(item) for item in (left.amount, *chosen)]
            if target.overlaps(sum_intervals(parts)):
                return ", ".join(item.label for item in chosen)
    return None


def _values_of(name: str, amounts: Iterable[_Printed]) -> set[Decimal]:
    return {amount.value for amount in amounts if amount.name == name}


def _restatement(
    table: BodyTable, block: list[BodyRow], left: _Side, right: _Side
) -> BodyRow | None:
    """뒤 기간에 적힌 소급 적용이나 재작성 금액이 차이와 같으면 그 행.

    앞 기간의 조정은 비교한 기말 잔액에 이미 들어 있다.
    """
    column = _column(table, block[-1], left)
    gap = sum_intervals(
        (right.interval(right.amount), left.interval(left.amount).scaled(Decimal(-1)))
    )
    for row in table.rows:
        value = row.cells[column].value
        name = "".join(row.label.split())
        restated = row.line > block[-1].line and _RESTATEMENT.search(name)
        if restated and value and Interval.of(value, table.precision).overlaps(gap):
            return row
    return None


def _column(table: BodyTable, closing: BodyRow, side: _Side) -> int:
    """비교한 기말 잔액이 있는 열."""
    return next(
        i
        for i, cell in enumerate(closing.cells)
        if side.amount.label == f"{closing.label} {table.columns[i]}" and cell.value is not None
    )


def _is_rounding(table: BodyTable, block: list[BodyRow], left: _Side, right: _Side) -> bool:
    """기말 잔액을 반올림한 변동 내역의 합으로 적으면 행마다 반 단위까지 어긋날 수 있다."""
    column = _column(table, block[-1], left)
    movements = sum(1 for row in block[:-1] if row.cells[column].value)
    half_unit = left.interval(left.amount).half_width
    allowed = total((half_unit * movements, right.interval(right.amount).half_width))
    return abs(total((left.amount.value, -right.amount.value))) <= allowed


def _evidence(base: Evidence, body: FilingBody, statement: Statement, amount: _Printed) -> Evidence:
    location = SourceLocation(body.file, amount.line, "")
    return Evidence(base.concept, f"{statement} {amount.label}", Decimal(1), amount.value, location)
