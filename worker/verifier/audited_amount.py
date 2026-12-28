"""보고서 본문의 재무제표 금액이 첨부된 감사보고서의 재무제표와 같은지 본다.

사업보고서에는 감사 결과가 반영된 재무제표를 실어야 한다. 감사보고서의 칸에는 항목 이름이 붙어 있지
않아 행의 이름으로 잇는다. 이름이 같아도 담은 범위가 다를 수 있으므로, 한 기간의 금액이 맞아 같은
항목임이 확인된 행에서만 다른 기간의 차이를 불일치로 본다.
"""

from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from enum import Enum, auto

from worker.parsing.audited import YEARS, AuditedRow, AuditedStatements
from worker.parsing.body import Statement
from worker.parsing.document import Cell
from worker.parsing.model import Scope, SourceLocation
from worker.parsing.statements import FilingStatements, PrintedCell, PrintedRow
from worker.verifier.calculation import MISMATCH_VERDICT
from worker.verifier.finding import Cause, Coverage, Evidence, Finding, Recalculation, Verdict
from worker.verifier.grouping import Amounts, matching_groups
from worker.verifier.interval import Interval, total
from worker.verifier.pairing import (
    cell_at,
    is_unreadable,
    pair_rows,
    plain_name,
    same_amounts,
    swapped_label,
)
from worker.verifier.rule import Rule

_ZERO = Decimal(0)
_UNSETTLED = frozenset({Verdict.REVIEW, Verdict.NOT_VERIFIABLE})

type _Judgement = tuple[Verdict, str, Cause | None]


class _Relation(Enum):
    SAME = auto()
    # 크기는 같고 부호만 다르다.
    OPPOSITE = auto()
    DIFFERENT = auto()
    # 둘 다 0이거나 비어 있다.
    EMPTY = auto()
    UNREADABLE = auto()


@dataclass(frozen=True, slots=True)
class _Year:
    """한 기간의 본문 금액과 감사보고서 금액."""

    printed: PrintedCell
    audited: Cell
    tolerance: Decimal
    relation: _Relation

    @property
    def difference(self) -> Decimal:
        return total((self.printed.value or _ZERO, -(self.audited.value or _ZERO)))


@dataclass(frozen=True, slots=True)
class _Pair:
    printed: PrintedRow
    audited: AuditedRow
    years: dict[int, _Year]


@dataclass(frozen=True, slots=True)
class _Table:
    rule: Rule
    statement: Statement
    scope: Scope
    printed_file: str
    audited_file: str
    printed: Sequence[PrintedRow]
    audited: Sequence[AuditedRow]
    pairs: dict[int, _Pair]
    # 짝을 찾지 못한 감사보고서 행.
    unpaired: Sequence[AuditedRow]
    # 금액이나 부호가 다를 때의 판정.
    mismatch: Verdict


def verify_audited_amounts(
    rule: Rule, statements: FilingStatements | None, audited: AuditedStatements | None
) -> tuple[Finding, ...]:
    """재무상태표, 손익계산서, 현금흐름표의 당기와 전기 금액을 비교한다."""
    if statements is None or audited is None:
        return (_whole(rule, None, None, "공시 원본이 없어 비교하지 않음"),)
    if not statements.rows and not statements.problems:
        return (_whole(rule, None, None, "XBRL 항목 이름이 붙은 재무제표를 찾지 못함"),)
    findings = [
        _whole(rule, statement, scope, f"{statement}를 읽지 못함: {problem}")
        for (statement, scope), problem in statements.problems.items()
        if scope in rule.applies_to.scopes and statement is not Statement.CHANGES_IN_EQUITY
    ]
    for (statement, scope), rows in statements.rows.items():
        # 자본변동표는 감사보고서의 열이 어느 자본 구성요소인지 이름만으로 확실히 알 수 없다.
        if scope not in rule.applies_to.scopes or statement is Statement.CHANGES_IN_EQUITY:
            continue
        if not rows:
            reason = "본문의 표에서 금액이 적힌 줄을 찾지 못함"
            findings.append(_whole(rule, statement, scope, reason))
            continue
        ends = [cell.period.end for row in rows for cell in row.cells if cell.period]
        if ends and not rule.is_valid_on(max(ends)):
            findings.append(_whole(rule, statement, scope, "규칙의 유효기간 밖"))
        elif (statement, scope) not in audited.rows:
            reason = _missing_reason(audited, statement, scope)
            findings.append(_whole(rule, statement, scope, reason))
        else:
            table = _table(rule, statements, audited, statement, scope)
            for i, row in enumerate(rows):
                findings.extend(_with_coverage(table, row, list(_verify_row(table, i, row))))
    return tuple(findings)


def _missing_reason(audited: AuditedStatements, statement: Statement, scope: Scope) -> str:
    if scope not in audited.files:
        return "첨부된 감사보고서가 없음"
    problems = ", ".join(dict.fromkeys(audited.problems.get(scope, ()))) or "표를 찾지 못함"
    return f"감사보고서의 {statement}를 읽지 못함: {problems}"


def _table(
    rule: Rule,
    statements: FilingStatements,
    audited: AuditedStatements,
    statement: Statement,
    scope: Scope,
) -> _Table:
    printed, others = statements.rows[statement, scope], audited.rows[statement, scope]
    pairs = pair_rows(printed, others)
    return _Table(
        rule,
        statement,
        scope,
        statements.file,
        audited.files[scope],
        printed,
        others,
        {i: _pair(printed[i], others[j]) for i, j in pairs.items()},
        [row for j, row in enumerate(others) if j not in pairs.values()],
        _mismatch_verdict(rule, printed),
    )


def _mismatch_verdict(rule: Rule, rows: Sequence[PrintedRow]) -> Verdict:
    ends = [cell.period.end for row in rows for cell in row.cells if cell.period]
    if rule.confirmed_from and ends and max(ends) < rule.confirmed_from:
        return Verdict.POSSIBLE
    return MISMATCH_VERDICT[rule.tier]


def _pair(printed: PrintedRow, audited: AuditedRow) -> _Pair:
    years: dict[int, _Year] = {}
    for year in range(YEARS):
        mine, theirs = cell_at(printed, year), audited.cells[year]
        if mine is not None and theirs is not None:
            value, other = mine.value or _ZERO, theirs.value or _ZERO
            interval = Interval.of(other, audited.precision)
            own = Interval.of(value, mine.precision)
            if is_unreadable(mine) or is_unreadable(theirs):
                relation = _Relation.UNREADABLE
            elif not value and not other:
                relation = _Relation.EMPTY
            elif own.overlaps(interval):
                relation = _Relation.SAME
            elif own.scaled(Decimal(-1)).overlaps(interval):
                relation = _Relation.OPPOSITE
            else:
                relation = _Relation.DIFFERENT
            tolerance = total((own.half_width, interval.half_width))
            years[year] = _Year(mine, theirs, tolerance, relation)
    return _Pair(printed, audited, years)


# ── 판정 ──────────────────────────────────────────────────


def _verify_row(table: _Table, index: int, row: PrintedRow) -> Iterator[Finding]:
    pair = table.pairs.get(index)
    if pair is None:
        if any(cell.value for cell in row.cells if cell.years_ago < YEARS):
            yield _unverifiable(table, row, None, "감사보고서에서 같은 항목을 찾지 못함")
        return
    if not any(year.printed.text for year in pair.years.values()):
        if any(year.audited.value for year in pair.years.values()):
            yield _unverifiable(table, row, None, "보고서 본문의 이 줄에는 금액이 적혀 있지 않음")
        return
    relations = [year.relation for year in pair.years.values()]
    differ_always = relations.count(_Relation.DIFFERENT) == YEARS
    if differ_always and _is_repeated(table, row) and not _swapped_with(table, pair):
        reason = "이름이 같은 항목이 여러 개라 감사보고서의 어느 항목인지 알 수 없음"
        yield _unverifiable(table, row, None, reason)
        return
    for number, year in pair.years.items():
        if year.relation is _Relation.EMPTY:
            continue
        if year.relation is _Relation.UNREADABLE:
            yield _unverifiable(table, row, year, _unreadable_reason(year))
            continue
        others = [y.relation for n, y in pair.years.items() if n != number]
        judgement = _judge(table, pair, number, others[0] if others else _Relation.EMPTY)
        yield _finding(table, pair, year, judgement)


def _judge(table: _Table, pair: _Pair, number: int, other: _Relation) -> _Judgement:
    year = pair.years[number]
    if year.relation is _Relation.SAME:
        return Verdict.CONSISTENT, "감사보고서의 금액과 같음", None
    if year.relation is _Relation.OPPOSITE:
        if other is _Relation.SAME:
            reason = "감사보고서의 금액과 부호만 반대임. 다른 기간에는 부호까지 같음"
            return table.mismatch, reason, Cause.SIGN
        # 비용을 양수로 적을지 음수로 적을지는 표마다 다르다.
        reason = "감사보고서의 금액과 크기가 같음. 부호를 적는 방식이 다름"
        return Verdict.CONSISTENT, reason, None
    if other is _Relation.DIFFERENT and (name := _swapped_with(table, pair)):
        reason = (
            f"감사보고서의 다른 항목({name}) 금액과 두 기간 모두 같음. "
            "두 문서 모두 두 항목을 담은 소계가 맞아 항목 이름이 바뀌어 적힌 것일 수 있음"
        )
        # 이름만으로 이은 줄은 다른 항목일 수 있어 등급과 관계없이 오류로 확정하지 않는다.
        return Verdict.POSSIBLE, reason, Cause.LABEL
    if other is _Relation.DIFFERENT:
        reason = "당기와 전기 모두 감사보고서와 다름. 이름이 같아도 담은 범위가 다를 수 있음"
        return Verdict.REVIEW, reason, Cause.COVERAGE
    if other not in (_Relation.SAME, _Relation.OPPOSITE):
        reason = "감사보고서와 다르지만 다른 기간에 맞는 금액이 없어 같은 항목인지 확인되지 않음"
        return Verdict.REVIEW, reason, Cause.COVERAGE
    return _judge_confirmed(table, pair, number, other)


def _judge_confirmed(table: _Table, pair: _Pair, number: int, other: _Relation) -> _Judgement:
    """다른 기간의 금액이 맞아 같은 항목임이 확인된 경우."""
    year = pair.years[number]
    mismatch = table.mismatch
    reason = "다른 기간에는 감사보고서와 맞는데 이 기간에는 다름"
    difference = abs(_oriented_difference(year, other))
    if (
        year.printed.text
        and "주당" not in pair.printed.label
        and difference <= year.tolerance * len(table.printed)
    ):
        reason = f"{reason}. 차이가 반올림한 금액을 더할 때 쌓이는 범위 안임"
        return Verdict.REVIEW, reason, Cause.COVERAGE
    if name := _line_of(table, pair, number, difference):
        reason = f"{reason}. 차이가 {name} 금액과 같아 이름이나 합계에 담은 범위가 다를 수 있음"
        return Verdict.REVIEW, reason, Cause.COVERAGE
    if _is_itemized(table, pair, number):
        reason = f"{reason}. 보고서 본문은 이 금액을 아래 줄로 나누어 적음"
        return Verdict.REVIEW, reason, Cause.COVERAGE
    if _is_taxed_apart(table, pair):
        reason = f"{reason}. 한 문서만 법인세효과를 따로 적어 세전과 세후 금액일 수 있음"
        return Verdict.REVIEW, reason, Cause.COVERAGE
    if not year.printed.text:
        return mismatch, f"{reason}. 보고서 본문에 금액이 비어 있음", Cause.AMOUNT
    if not year.audited.text:
        return Verdict.REVIEW, f"{reason}. 감사보고서에 금액이 비어 있음", Cause.COVERAGE
    for moved in table.pairs.values():
        there = moved.years.get(number)
        if (
            moved is not pair
            and there
            and there.relation is _Relation.DIFFERENT
            and abs(total((there.difference, year.difference))) <= year.tolerance
        ):
            reason = f"{reason}. {moved.printed.label} 항목과 분류가 달라진 금액일 수 있음"
            return mismatch, reason, Cause.AMOUNT
    return mismatch, reason, Cause.AMOUNT


def _oriented_difference(year: _Year, other: _Relation) -> Decimal:
    """부호를 적는 방식이 다른 줄이면 감사보고서의 부호를 뒤집어 뺀다."""
    if other is _Relation.OPPOSITE:
        return total((year.printed.value or _ZERO, year.audited.value or _ZERO))
    return year.difference


def _line_of(table: _Table, pair: _Pair, number: int, difference: Decimal) -> str | None:
    """차이와 금액이 같은 다른 줄의 이름.

    본문이나 감사보고서 한쪽에만 있는 줄은 합계에 담은 범위가 다르거나 이름이 다른 경우다. 양쪽에
    있는 줄은 소계에 넣기도 하고 따로 두기도 하는 것만 본다. 재무상태표의 매각예정자산과
    현금흐름표의 환율변동효과가 그렇다. 나머지는 실제로 다르게 분류한 것이다.
    """
    amounts: list[tuple[str, Decimal | None]] = []
    for i, row in enumerate(table.printed):
        cell = cell_at(row, number)
        if i not in table.pairs and cell:
            amounts.append((row.label, cell.value))
    # 본문 칸이 비었으면 그 금액을 적은 본문의 다른 줄만 본다.
    others = table.audited if pair.years[number].printed.text else ()
    for other in others:
        is_optional = table.statement is Statement.FINANCIAL_POSITION or "환율" in other.label
        audited = other.cells[number]
        if audited and other is not pair.audited and (is_optional or other in table.unpaired):
            amounts.append((other.label, audited.value))
    # 단위 아래를 반올림하지 않고 버린 표가 있어 한 단위까지 같다고 본다.
    tolerance = pair.years[number].tolerance * 2
    for label, value in amounts:
        if value and abs(total((abs(value), -difference))) <= tolerance:
            return label
    return None


def _is_itemized(table: _Table, pair: _Pair, number: int) -> bool:
    """본문의 빈칸 바로 아래에 이어진, 감사보고서에 없는 줄들의 합이 감사보고서의 금액과 같은지."""
    year = pair.years[number]
    if year.printed.text:
        return False
    added: list[Decimal] = [-(year.audited.value or _ZERO)]
    start = next(i for i, row in enumerate(table.printed) if row is pair.printed) + 1
    for i in range(start, len(table.printed)):
        cell = cell_at(table.printed[i], number)
        if i in table.pairs or cell is None:
            break
        added.append(cell.value or _ZERO)
        if abs(total(added)) <= year.tolerance * len(added):
            return True
    return False


def _is_taxed_apart(table: _Table, pair: _Pair) -> bool:
    """기타포괄손익에 속한 줄이고, 한 문서에만 기타포괄손익의 법인세효과 줄이 있는지."""
    if table.statement is not Statement.PROFIT_OR_LOSS or "주당" in pair.printed.label:
        return False
    found: list[bool] = []
    for rows, mine in ((table.printed, pair.printed), (table.audited, pair.audited)):
        names = [plain_name(row.label) for row in rows]
        start = next((i for i, name in enumerate(names) if name.startswith("기타포괄손익")), None)
        if start is None or not any(row is mine for row in rows[start + 1 :]):
            return False
        found.append(any("법인세" in name for name in names[start + 1 :]))
    return found[0] != found[1]


def _is_repeated(table: _Table, row: PrintedRow) -> bool:
    name = plain_name(row.label)
    return any(
        Counter(plain_name(other.label) for other in rows)[name] > 1
        for rows in (table.printed, table.audited)
    )


def _swapped_with(table: _Table, pair: _Pair) -> str | None:
    """두 기간 모두 감사보고서의 다른 줄과 금액이 서로 바뀌어 있으면 그 줄의 이름."""
    return swapped_label(table.printed, table.audited, pair.printed, pair.audited)


def _unreadable_reason(year: _Year) -> str:
    if is_unreadable(year.printed):
        return f"보고서 본문의 금액을 읽을 수 없음: {year.printed.text}"
    return f"감사보고서의 금액을 읽을 수 없음: {year.audited.text}"


# ── 범위 설명 ─────────────────────────────────────────────


def _with_coverage(table: _Table, row: PrintedRow, findings: list[Finding]) -> list[Finding]:
    """확정하지 못한 줄에, 합치면 두 문서가 맞는 줄 묶음을 덧붙인다. 판정은 그대로다."""
    if not any(finding.verdict in _UNSETTLED for finding in findings):
        return findings
    matched = [p for p in table.pairs.values() if same_amounts(p.printed, p.audited)]
    printed = _unmatched(table.printed, [pair.printed for pair in matched])
    audited = _unmatched(table.audited, [pair.audited for pair in matched])
    target = next((i for i, (other, _) in enumerate(printed) if other is row), None)
    if target is None:
        return findings
    groups = matching_groups([a for _, a in printed], [a for _, a in audited], target)
    if not groups:
        return findings
    if len(groups) > 1:
        note = f"두 기간 모두 맞는 줄 묶음이 {len(groups)}개라 어느 것인지 정하지 못함"
        coverages = [Coverage(note)] * YEARS
    else:
        mine = [printed[i] for i in groups[0].printed]
        theirs = [audited[i] for i in groups[0].audited]
        note = f"본문의 {_sum_of(mine)} = 감사보고서의 {_sum_of(theirs)}. 두 기간 모두 맞음" + (
            "(부호는 반대로 적음)" if groups[0].opposite else ""
        )
        coverages = [
            Coverage(
                note,
                (
                    *(_line(table.printed_file, r, a.values[year]) for r, a in mine),
                    *(_line(table.audited_file, r, a.values[year]) for r, a in theirs),
                ),
            )
            for year in range(YEARS)
        ]
    # 줄 전체의 결과에는 기간이 없어 당기 금액을 적는다.
    years = {cell.period: cell.years_ago for cell in row.cells}
    return [
        replace(f, coverage=coverages[years.get(f.period, 0)]) if f.verdict in _UNSETTLED else f
        for f in findings
    ]


def _unmatched[R: (PrintedRow, AuditedRow)](
    rows: Sequence[R], matched: Sequence[R]
) -> list[tuple[R, Amounts]]:
    """다른 문서에서 짝을 찾지 못했거나 금액이 다른 줄과 두 기간의 금액."""
    return [
        (row, amounts)
        for row in rows
        if not any(row is other for other in matched) and (amounts := _amounts(row))
    ]


def _amounts(row: PrintedRow | AuditedRow) -> Amounts | None:
    """두 기간의 금액. 없거나 읽을 수 없는 칸이 있거나 모두 0이면 None."""
    cells = [
        cell_at(row, year) if isinstance(row, PrintedRow) else row.cells[year]
        for year in range(YEARS)
    ]
    if any(cell is None or is_unreadable(cell) for cell in cells):
        return None
    current, prior = ((cell and cell.value) or _ZERO for cell in cells)
    if not current and not prior:
        return None
    precision = row.cells[0].precision if isinstance(row, PrintedRow) else row.precision
    return Amounts((current, prior), Interval.of(_ZERO, precision).half_width)


def _sum_of(lines: Sequence[tuple[PrintedRow | AuditedRow, Amounts]]) -> str:
    return " + ".join(row.label for row, _ in lines)


def _line(file: str, row: PrintedRow | AuditedRow, value: Decimal) -> Evidence:
    concept = row.concept if isinstance(row, PrintedRow) else ""
    return Evidence(concept, row.label, Decimal(1), value, SourceLocation(file, row.line, ""))


# ── 결과 ──────────────────────────────────────────────────


def _finding(table: _Table, pair: _Pair, year: _Year, judgement: _Judgement) -> Finding:
    verdict, reason, cause = judgement
    printed, audited = year.printed.value or _ZERO, year.audited.value or _ZERO
    concept = pair.printed.concept
    return Finding(
        rule_id=table.rule.id,
        rule_version=table.rule.version,
        verdict=verdict,
        statement=f"보고서와 감사보고서의 {table.statement} - {table.scope}",
        scope=table.scope,
        period=year.printed.period,
        total_concept=concept,
        total_label=pair.printed.label,
        reason=reason,
        recalculation=Recalculation(
            reported=printed,
            computed=audited,
            difference=year.difference,
            tolerance=year.tolerance,
            expression=f"감사보고서 {pair.audited.label} = {audited:,f}",
        ),
        evidence=(
            Evidence(
                concept,
                pair.printed.label,
                Decimal(1),
                printed,
                SourceLocation(table.printed_file, pair.printed.line, year.printed.context_id),
            ),
            Evidence(
                concept,
                f"감사보고서 {pair.audited.label}",
                Decimal(1),
                audited,
                SourceLocation(table.audited_file, pair.audited.line, ""),
            ),
        ),
        cause=cause,
    )


def _unverifiable(table: _Table, row: PrintedRow, year: _Year | None, reason: str) -> Finding:
    return Finding(
        rule_id=table.rule.id,
        rule_version=table.rule.version,
        verdict=Verdict.NOT_VERIFIABLE,
        statement=f"보고서와 감사보고서의 {table.statement} - {table.scope}",
        scope=table.scope,
        period=year.printed.period if year else None,
        total_concept=row.concept,
        total_label=row.label,
        reason=reason,
    )


def _whole(rule: Rule, statement: Statement | None, scope: Scope | None, reason: str) -> Finding:
    return Finding(
        rule_id=rule.id,
        rule_version=rule.version,
        verdict=Verdict.NOT_VERIFIABLE,
        statement=f"보고서와 감사보고서의 {statement or '재무제표'}"
        + (f" - {scope}" if scope else ""),
        scope=scope,
        period=None,
        total_concept="",
        total_label="전체 항목",
        reason=reason,
    )
