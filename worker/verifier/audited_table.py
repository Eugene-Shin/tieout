"""보고서 본문의 재무제표 표를 첨부된 감사보고서의 같은 표와 짝짓는다. 판정은 규칙마다 따로 한다."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum, auto

from worker.parsing.audited import YEARS, AuditedRow, AuditedStatements
from worker.parsing.body import Statement
from worker.parsing.document import Cell
from worker.parsing.model import Scope, SourceLocation
from worker.parsing.statements import FilingStatements, PrintedCell, PrintedRow
from worker.verifier.calculation import MISMATCH_VERDICT
from worker.verifier.finding import Cause, Evidence, Finding, Recalculation, Verdict
from worker.verifier.interval import Interval, total
from worker.verifier.pairing import cell_at, is_unreadable, pair_rows
from worker.verifier.rule import Rule

_ZERO = Decimal(0)
OPPOSITE = {
    Scope.CONSOLIDATED: Scope.SEPARATE,
    Scope.SEPARATE: Scope.CONSOLIDATED,
}


class Relation(Enum):
    SAME = auto()
    # 크기는 같고 부호만 다르다.
    OPPOSITE = auto()
    DIFFERENT = auto()
    # 둘 다 0이거나 비어 있다.
    EMPTY = auto()
    UNREADABLE = auto()


@dataclass(frozen=True, slots=True)
class Year:
    """한 기간의 본문 금액과 감사보고서 금액."""

    printed: PrintedCell
    audited: Cell
    tolerance: Decimal
    relation: Relation

    @property
    def difference(self) -> Decimal:
        return total((self.printed.value or _ZERO, -(self.audited.value or _ZERO)))


@dataclass(frozen=True, slots=True)
class Pair:
    printed: PrintedRow
    audited: AuditedRow
    years: dict[int, Year]


@dataclass(frozen=True, slots=True)
class Table:
    rule: Rule
    statement: Statement
    scope: Scope
    printed_file: str
    audited_file: str
    printed: Sequence[PrintedRow]
    audited: Sequence[AuditedRow]
    pairs: dict[int, Pair]
    # 짝을 찾지 못한 감사보고서 행.
    unpaired: Sequence[AuditedRow]
    # 연결 표라면 별도, 별도 표라면 연결 감사보고서의 같은 재무제표. 없으면 비어 있다.
    opposite: Sequence[AuditedRow]
    # 금액이나 부호가 다를 때의 판정.
    mismatch: Verdict

    @property
    def name(self) -> str:
        """결과에 적는 표 이름."""
        return f"보고서와 감사보고서의 {self.statement} - {self.scope}"


def compared_tables(
    rule: Rule, statements: FilingStatements | None, audited: AuditedStatements | None
) -> Iterator[Table | Finding]:
    """감사보고서와 비교할 수 있는 표마다 Table을, 비교할 수 없는 표는 "검증 불가"를 돌려준다."""
    if statements is None or audited is None:
        yield whole(rule, None, None, "공시 원본이 없어 비교하지 않음")
        return
    if not statements.rows and not statements.problems:
        yield whole(rule, None, None, "XBRL 항목 이름이 붙은 재무제표를 찾지 못함")
        return
    for (statement, scope), problem in statements.problems.items():
        if scope in rule.applies_to.scopes and statement is not Statement.CHANGES_IN_EQUITY:
            yield whole(rule, statement, scope, f"{statement}를 읽지 못함: {problem}")
    for (statement, scope), rows in statements.rows.items():
        # 자본변동표는 감사보고서의 열이 어느 자본 구성요소인지 이름만으로 확실히 알 수 없다.
        if scope not in rule.applies_to.scopes or statement is Statement.CHANGES_IN_EQUITY:
            continue
        if not rows:
            yield whole(rule, statement, scope, "본문의 표에서 금액이 적힌 줄을 찾지 못함")
            continue
        ends = [cell.period.end for row in rows for cell in row.cells if cell.period]
        if ends and not rule.is_valid_on(max(ends)):
            yield whole(rule, statement, scope, "규칙의 유효기간 밖")
        elif (statement, scope) not in audited.rows:
            yield whole(rule, statement, scope, _missing_reason(audited, statement, scope))
        else:
            yield _table(rule, statements, audited, statement, scope)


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
) -> Table:
    printed, others = statements.rows[statement, scope], audited.rows[statement, scope]
    pairs = pair_rows(printed, others)
    return Table(
        rule,
        statement,
        scope,
        statements.file,
        audited.files[scope],
        printed,
        others,
        {i: pair_of(printed[i], others[j]) for i, j in pairs.items()},
        [row for j, row in enumerate(others) if j not in pairs.values()],
        audited.rows.get((statement, OPPOSITE[scope]), ()),
        _mismatch_verdict(rule, printed),
    )


def _mismatch_verdict(rule: Rule, rows: Sequence[PrintedRow]) -> Verdict:
    ends = [cell.period.end for row in rows for cell in row.cells if cell.period]
    if rule.confirmed_from and ends and max(ends) < rule.confirmed_from:
        return Verdict.POSSIBLE
    return MISMATCH_VERDICT[rule.tier]


def pair_of(printed: PrintedRow, audited: AuditedRow) -> Pair:
    years: dict[int, Year] = {}
    for year in range(YEARS):
        mine, theirs = cell_at(printed, year), audited.cells[year]
        if mine is not None and theirs is not None:
            value, other = mine.value or _ZERO, theirs.value or _ZERO
            interval = Interval.of(other, audited.precision)
            own = Interval.of(value, mine.precision)
            if is_unreadable(mine) or is_unreadable(theirs):
                relation = Relation.UNREADABLE
            elif not value and not other:
                relation = Relation.EMPTY
            elif own.overlaps(interval):
                relation = Relation.SAME
            elif own.scaled(Decimal(-1)).overlaps(interval):
                relation = Relation.OPPOSITE
            else:
                relation = Relation.DIFFERENT
            tolerance = total((own.half_width, interval.half_width))
            years[year] = Year(mine, theirs, tolerance, relation)
    return Pair(printed, audited, years)


def compare(
    table: Table, pair: Pair, year: Year, verdict: Verdict, reason: str, cause: Cause | None
) -> Finding:
    """본문의 한 칸과 감사보고서의 같은 칸을 나란히 적은 결과."""
    printed, audited = year.printed.value or _ZERO, year.audited.value or _ZERO
    concept = pair.printed.concept
    return Finding(
        rule_id=table.rule.id,
        rule_version=table.rule.version,
        verdict=verdict,
        statement=table.name,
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


def unverifiable(table: Table, row: PrintedRow, year: Year | None, reason: str) -> Finding:
    return Finding(
        rule_id=table.rule.id,
        rule_version=table.rule.version,
        verdict=Verdict.NOT_VERIFIABLE,
        statement=table.name,
        scope=table.scope,
        period=year.printed.period if year else None,
        total_concept=row.concept,
        total_label=row.label,
        reason=reason,
    )


def whole(rule: Rule, statement: Statement | None, scope: Scope | None, reason: str) -> Finding:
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
