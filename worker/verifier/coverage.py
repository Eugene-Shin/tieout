"""판정을 확정하지 못한 줄에, 두 문서가 담은 범위의 차이를 설명하는 줄 묶음을 붙인다."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from functools import cached_property

from pydantic import BaseModel, ConfigDict

from worker.parsing.audited import YEARS, AuditedRow, AuditedStatements
from worker.parsing.body import Statement
from worker.parsing.model import Scope, SourceLocation
from worker.parsing.statements import FilingStatements, PrintedRow
from worker.verifier.audited_table import Table, compared_tables
from worker.verifier.finding import Cause, Coverage, Evidence, Finding, Verdict
from worker.verifier.grouping import MAX_LINES, Amounts, Group, chosen_group, matching_groups
from worker.verifier.interval import Interval
from worker.verifier.pairing import cell_at, is_unreadable, plain_name, same_amounts
from worker.verifier.rule import Rule
from worker.verifier.section import sections

_ZERO = Decimal(0)
_UNSETTLED = frozenset({Verdict.REVIEW, Verdict.NOT_VERIFIABLE})


class CoverageLine(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    label: str
    # 현금흐름표의 활동이나 재무상태표의 큰 분류. 없으면 빈 글자.
    section: str
    # 당기, 전기 순서.
    values: tuple[Decimal, Decimal]
    tolerance: Decimal

    @property
    def amounts(self) -> Amounts:
        return Amounts(self.values, self.tolerance)


class CoverageTable(BaseModel):
    """두 문서에서 서로 짝이 맞지 않는 줄. 금액이 맞는 짝이 있는 줄은 빠져 있다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    statement: Statement
    scope: Scope
    printed: tuple[CoverageLine, ...]
    audited: tuple[CoverageLine, ...]
    # 설명할 본문 줄의 번호.
    target: int

    def groups(self) -> tuple[Group, ...]:
        """코드로 찾은 묶음. 줄이 적은 것만 본다."""
        mine = [line.amounts for line in self.printed]
        return matching_groups(mine, [line.amounts for line in self.audited], self.target)

    def chosen(self, printed: Sequence[int], audited: Sequence[int]) -> Group | None:
        """고른 줄 가운데 더해서 두 기간이 모두 맞는 묶음이 하나면 Group."""
        mine = [line.amounts for line in self.printed]
        theirs = [line.amounts for line in self.audited]
        return chosen_group(mine, theirs, printed, audited, self.target)

    @property
    def is_searched(self) -> bool:
        """줄이 적어 코드가 모든 묶음을 이미 찾아 봤는지."""
        return len(self.printed) + len(self.audited) <= MAX_LINES

    def note(self, group: Group) -> str:
        mine = " + ".join(self.printed[i].label for i in group.printed)
        theirs = " + ".join(self.audited[i].label for i in group.audited)
        sign = "(부호는 반대로 적음)" if group.opposite else ""
        return f"본문의 {mine} = 감사보고서의 {theirs}. 두 기간 모두 맞음{sign}"


@dataclass(frozen=True, slots=True)
class Unsettled:
    """설명할 줄 하나와 원문의 줄."""

    table: CoverageTable
    printed_file: str
    audited_file: str
    printed: Sequence[PrintedRow]
    audited: Sequence[AuditedRow]

    def coverage(self, group: Group, year: int = 0) -> Coverage:
        mine = [(self.printed[i], self.table.printed[i].values[year]) for i in group.printed]
        theirs = [(self.audited[i], self.table.audited[i].values[year]) for i in group.audited]
        return Coverage(
            self.table.note(group),
            (
                *(_evidence(self.printed_file, row, value) for row, value in mine),
                *(_evidence(self.audited_file, row, value) for row, value in theirs),
            ),
        )


class CoverageTables:
    """감사보고서 비교에서 묶음을 찾지 못한 "검토 필요"의 표."""

    def __init__(
        self, rule: Rule, statements: FilingStatements | None, audited: AuditedStatements | None
    ) -> None:
        self._rule, self._statements, self._audited = rule, statements, audited

    @cached_property
    def _tables(self) -> dict[tuple[str, Scope | None], Table]:
        found = compared_tables(self._rule, self._statements, self._audited)
        return {(t.name, t.scope): t for t in found if isinstance(t, Table)}

    def of(self, finding: Finding) -> Unsettled | None:
        """물을 지적이 아니면 None."""
        if (
            finding.rule_id != self._rule.id
            or finding.verdict is not Verdict.REVIEW
            or finding.cause is not Cause.COVERAGE
            or finding.coverage is not None
        ):
            return None
        table = self._tables[finding.statement, finding.scope]
        line = finding.evidence[0].location.line
        return unsettled(table, next(row for row in table.printed if row.line == line))


def with_coverage(table: Table, row: PrintedRow, findings: Sequence[Finding]) -> Sequence[Finding]:
    """확정하지 못한 줄에, 합치면 두 문서가 맞는 줄 묶음을 덧붙인다. 판정은 그대로다."""
    if not any(finding.verdict in _UNSETTLED for finding in findings):
        return findings
    found = unsettled(table, row)
    groups = found.table.groups() if found else ()
    if not found or not groups:
        return findings
    if len(groups) > 1:
        note = f"두 기간 모두 맞는 줄 묶음이 {len(groups)}개라 어느 것인지 정하지 못함"
        coverages = [Coverage(note)] * YEARS
    else:
        coverages = [found.coverage(groups[0], year) for year in range(YEARS)]
    # 줄 전체의 결과에는 기간이 없어 당기 금액을 적는다.
    years = {cell.period: cell.years_ago for cell in row.cells}
    return [
        replace(f, coverage=coverages[years.get(f.period, 0)]) if f.verdict in _UNSETTLED else f
        for f in findings
    ]


def unsettled(table: Table, row: PrintedRow) -> Unsettled | None:
    """금액을 읽을 수 없는 줄이면 None."""
    matched = [p for p in table.pairs.values() if same_amounts(p.printed, p.audited)]
    printed = _unmatched(table.printed, [pair.printed for pair in matched])
    audited = _unmatched(table.audited, [pair.audited for pair in matched])
    target = next((i for i, (other, _) in enumerate(printed) if other is row), None)
    if target is None:
        return None
    return Unsettled(
        CoverageTable(
            statement=table.statement,
            scope=table.scope,
            printed=tuple(line for _, line in printed),
            audited=tuple(line for _, line in audited),
            target=target,
        ),
        table.printed_file,
        table.audited_file,
        [row for row, _ in printed],
        [row for row, _ in audited],
    )


def _unmatched[R: (PrintedRow, AuditedRow)](
    rows: Sequence[R], matched: Sequence[R]
) -> list[tuple[R, CoverageLine]]:
    """다른 문서에서 짝을 찾지 못했거나 금액이 다른 줄."""
    named = sections([plain_name(row.label) for row in rows])
    return [
        (row, line)
        for row, section in zip(rows, named, strict=True)
        if not any(row is other for other in matched) and (line := _line(row, section))
    ]


def _line(row: PrintedRow | AuditedRow, section: str) -> CoverageLine | None:
    """두 기간의 금액이 있는 줄. 없거나 읽을 수 없는 칸이 있거나 모두 0이면 None."""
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
    return CoverageLine(
        label=row.label,
        section=section,
        values=(current, prior),
        tolerance=Interval.of(_ZERO, precision).half_width,
    )


def _evidence(file: str, row: PrintedRow | AuditedRow, value: Decimal) -> Evidence:
    concept = row.concept if isinstance(row, PrintedRow) else ""
    return Evidence(concept, row.label, Decimal(1), value, SourceLocation(file, row.line, ""))
