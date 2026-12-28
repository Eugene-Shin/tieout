"""판정을 확정하지 못한 줄에, 두 문서가 담은 범위의 차이를 설명하는 줄 묶음을 붙인다."""

from collections.abc import Sequence
from dataclasses import replace
from decimal import Decimal

from worker.parsing.audited import YEARS, AuditedRow
from worker.parsing.model import SourceLocation
from worker.parsing.statements import PrintedRow
from worker.verifier.audited_table import Table
from worker.verifier.finding import Coverage, Evidence, Finding, Verdict
from worker.verifier.grouping import Amounts, matching_groups
from worker.verifier.interval import Interval
from worker.verifier.pairing import cell_at, is_unreadable, same_amounts

_ZERO = Decimal(0)
_UNSETTLED = frozenset({Verdict.REVIEW, Verdict.NOT_VERIFIABLE})


def with_coverage(table: Table, row: PrintedRow, findings: Sequence[Finding]) -> Sequence[Finding]:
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
