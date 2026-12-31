"""표에 적힌 금액 단위가 본문 재무제표와 맞는지 본다.

단위를 잘못 적으면 숫자는 본문과 같은데 읽은 금액만 1,000배나 100만 배가 된다. 그래서 항목 이름을
잇지 않고 숫자만 비교한다. 적힌 단위로 맞는 숫자가 없고 다른 단위로 읽어야 맞을 때만 지적한다.
"""

import re
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal

from worker.parsing.audited import AuditedStatements
from worker.parsing.body import Statement
from worker.parsing.document import UNIT_EXPONENT, Cell
from worker.parsing.model import Scope, SourceLocation
from worker.parsing.notes import FilingNotes, NoteProblem, NoteRow, NoteTable, note_title
from worker.parsing.statements import FilingStatements, PrintedCell, PrintedRow
from worker.parsing.table import PER_SHARE, written_units
from worker.verifier.calculation import MISMATCH_VERDICT
from worker.verifier.finding import Cause, Evidence, Finding, Recalculation, TablePlace, Verdict
from worker.verifier.interval import Interval, total
from worker.verifier.rule import Rule
from worker.verifier.table_shift import has_wrong_unit

# 우연히 같은 숫자를 막는 기준. 공식 기준이 아니라 이미 본 공시에서 정한 값이다.
_DIGITS = 6
# 표의 단위를 따르지 않는 행과 열.
_OWN_UNIT = re.compile(rf"천\s*원|백만\s*원|단위|주식|\(주\)|{PER_SHARE.pattern}|\(원\)|좌수")


@dataclass(frozen=True, slots=True)
class _Match:
    """단위를 빼고 숫자가 같은 표의 칸과 본문의 칸."""

    row: NoteRow
    cell: Cell
    printed: PrintedRow
    amount: PrintedCell


@dataclass(frozen=True, slots=True)
class _Kind:
    """보는 표의 종류와, 지적하는 데 필요한 같은 숫자의 수."""

    name: str
    matches: int
    # 적힌 단위로 맞는 숫자를 이 비율까지 우연으로 본다.
    chance: Decimal


_NOTE = _Kind("주석", 2, Decimal(0))
_SUMMARY = _Kind("요약재무정보", 3, Decimal("0.1"))

# 단위(10의 거듭제곱)마다, 본문 금액을 그 단위로 적었을 때의 숫자.
type _Printed = Mapping[int, Mapping[int, tuple[PrintedRow, PrintedCell]]]


def verify_note_units(
    rule: Rule,
    notes: FilingNotes | None,
    statements: FilingStatements | None,
    audited: AuditedStatements | None,
) -> tuple[Finding, ...]:
    """주석 표마다 적힌 단위를 본문 재무제표와 비교한다."""
    if notes is None or statements is None:
        return (_unverifiable(rule, _NOTE, None, "공시 원본이 없어 비교하지 않음"),)
    if reason := _unusable(rule, statements, audited):
        return (_unverifiable(rule, _NOTE, None, reason),)
    printed = _printed(statements)
    findings: list[Finding] = []
    for scope in rule.applies_to.scopes:
        tables = [table for table in notes.tables if table.scope is scope]
        problems = [problem for problem in notes.problems if problem.scope is scope]
        findings.extend(_verify_all(rule, _NOTE, scope, notes.file, tables, problems, printed))
    return tuple(findings)


def verify_summary_units(
    rule: Rule,
    notes: FilingNotes | None,
    statements: FilingStatements | None,
    audited: AuditedStatements | None,
) -> tuple[Finding, ...]:
    """요약재무정보의 표마다 적힌 단위를 본문 재무제표와 비교한다."""
    if notes is None or statements is None:
        return (_unverifiable(rule, _SUMMARY, None, "공시 원본이 없어 비교하지 않음"),)
    reason = _unusable(rule, statements, audited)
    if not reason and not notes.summary and not notes.summary_problems:
        # 소규모기업은 적지 않아도 된다(작성기준 제5-1-1조).
        reason = "요약재무정보의 표가 없음. 소규모기업은 생략할 수 있음"
    if reason:
        return (_unverifiable(rule, _SUMMARY, None, reason),)
    tables, problems, printed = notes.summary, notes.summary_problems, _printed(statements)
    return tuple(_verify_all(rule, _SUMMARY, None, notes.file, tables, problems, printed))


def _verify_all(
    rule: Rule,
    kind: _Kind,
    scope: Scope | None,
    file: str,
    tables: Sequence[NoteTable],
    problems: Sequence[NoteProblem],
    printed: _Printed,
) -> Iterator[Finding]:
    found = [_verify(rule, kind, file, table, printed) for table in tables]
    yield from (finding for finding in found if finding)
    # 가리지 못한 표는 수가 많아 이유마다 하나로 센다.
    unread: dict[str, list[TablePlace]] = defaultdict(list)
    for problem in problems:
        unread[problem.reason].append(_place(kind, file, problem))
    for table, finding in zip(tables, found, strict=True):
        if finding is None:
            reason = "본문과 같은 숫자가 적어 단위를 가릴 수 없음"
            unread[reason].append(_place(kind, file, table))
    for reason, places in unread.items():
        missing = _unverifiable(rule, kind, scope, reason)
        label = f"{kind.name} 표 {len(places)}개"
        yield replace(missing, total_label=label, tables=tuple(places))


def _place(kind: _Kind, file: str, table: NoteTable | NoteProblem) -> TablePlace:
    """예: `주석 15 순확정급여부채`."""
    names = (kind.name, str(table.number or ""), note_title(table.heading))
    return TablePlace(" ".join(filter(None, names)), SourceLocation(file, table.line, ""))


def _unusable(rule: Rule, statements: FilingStatements, audited: AuditedStatements | None) -> str:
    ends = [
        cell.period.end
        for rows in statements.rows.values()
        for row in rows
        for cell in row.cells
        if cell.period
    ]
    if not ends:
        return "본문의 재무제표를 읽지 못함"
    if not rule.is_valid_on(max(ends)):
        return "규칙의 유효기간 밖"
    if has_wrong_unit(rule, statements, audited):
        return "본문 재무제표의 단위가 감사보고서와 달라 비교하지 않음"
    return ""


def _printed(statements: FilingStatements) -> _Printed:
    found: dict[int, dict[int, tuple[PrintedRow, PrintedCell]]] = {
        exponent: {} for exponent in UNIT_EXPONENT.values()
    }
    for (statement, _), rows in statements.rows.items():
        if statement is Statement.CHANGES_IN_EQUITY:
            continue
        for row in rows:
            for cell in row.cells:
                if cell.value and not PER_SHARE.search(row.label):
                    for exponent, numbers in found.items():
                        for number in _written(cell.value, exponent):
                            numbers.setdefault(number, (row, cell))
    return found


def _written(value: Decimal, exponent: int) -> Iterator[int]:
    """금액을 그 단위로 적은 숫자. 반올림하거나 버린 것을 모두 돌려준다."""
    whole, rest = divmod(int(abs(value)), 10**exponent)
    yield from (n for n in (whole, whole + 1 if rest else whole) if _is_telling(n))


def _is_telling(number: int) -> bool:
    return len(str(number).rstrip("0")) >= _DIGITS


def _verify(
    rule: Rule, kind: _Kind, file: str, table: NoteTable, printed: _Printed
) -> Finding | None:
    """단위를 가릴 수 없는 표는 None."""
    # 원과 주식 수를 함께 적은 표는 어느 숫자가 금액인지 알 수 없다.
    if len(written_units(list(table.captions))) != 1:
        return None
    written = -(table.precision.digits or 0)
    matches = {e: _matches(table, written, numbers) for e, numbers in printed.items()}
    exponent = max(matches, key=lambda e: len(matches[e]))
    right, best = matches[written], matches[exponent]
    if len(best) >= kind.matches and len(right) <= kind.chance * len(best):
        names = {exponent: name for name, exponent in UNIT_EXPONENT.items()}
        reason = (
            f"표의 단위는 {names[written]}인데 본문과 같은 숫자 {len(best)}개가 "
            f"{names[exponent]} 단위여야 맞음. 표에 적힌 단위가 잘못되었을 수 있음"
        )
        verdict = MISMATCH_VERDICT[rule.tier]
        return _finding(rule, kind, file, table, best, verdict, reason, Cause.UNIT)
    if len(right) >= kind.matches:
        reason = f"본문과 같은 숫자 {len(right)}개가 적힌 단위로 맞음"
        return _finding(rule, kind, file, table, right, Verdict.CONSISTENT, reason, None)
    return None


def _matches(
    table: NoteTable, written: int, numbers: Mapping[int, tuple[PrintedRow, PrintedCell]]
) -> list[_Match]:
    """같은 숫자가 되풀이되면 처음 것만 센다."""
    found: dict[int, _Match] = {}
    for row in table.rows:
        if _OWN_UNIT.search(" ".join(row.labels)):
            continue
        for cell, names in zip(row.cells, table.columns, strict=True):
            if cell.value is None or _OWN_UNIT.search(" ".join(names)):
                continue
            number = int(abs(cell.value).scaleb(-written))
            if number in numbers:
                found.setdefault(number, _Match(row, cell, *numbers[number]))
    return list(found.values())


def _finding(
    rule: Rule,
    kind: _Kind,
    file: str,
    table: NoteTable,
    matches: Sequence[_Match],
    verdict: Verdict,
    reason: str,
    cause: Cause | None,
) -> Finding:
    first = matches[0]
    shown = abs(first.cell.value or Decimal(0))
    amount = abs(first.amount.value or Decimal(0))
    widths = [
        Interval.of(Decimal(0), precision).half_width
        for precision in (table.precision, first.amount.precision)
    ]
    return Finding(
        rule_id=rule.id,
        rule_version=rule.version,
        verdict=verdict,
        statement=f"본문과 {kind.name}"
        + (f" {table.number}" if table.number else "")
        + (f" - {table.scope}" if table.scope else ""),
        scope=table.scope,
        period=first.amount.period,
        total_concept="",
        total_label="표 전체",
        reason=reason,
        recalculation=Recalculation(
            reported=shown,
            computed=amount,
            difference=total((shown, -amount)),
            tolerance=total(widths),
            expression=f"본문 {first.printed.label} = {amount:,f}",
        ),
        evidence=(
            _note_evidence(file, first),
            Evidence(
                first.printed.concept,
                f"본문 {first.printed.label}",
                Decimal(1),
                first.amount.value or Decimal(0),
                SourceLocation(file, first.printed.line, first.amount.context_id),
            ),
            *(_note_evidence(file, match) for match in matches[1:]),
        ),
        cause=cause,
    )


def _note_evidence(file: str, match: _Match) -> Evidence:
    label = " / ".join(dict.fromkeys(name for name in match.row.labels if name))
    value = match.cell.value or Decimal(0)
    return Evidence("", label, Decimal(1), value, SourceLocation(file, match.row.line, ""))


def _unverifiable(rule: Rule, kind: _Kind, scope: Scope | None, reason: str) -> Finding:
    return Finding(
        rule_id=rule.id,
        rule_version=rule.version,
        verdict=Verdict.NOT_VERIFIABLE,
        statement=f"본문과 {kind.name}" + (f" - {scope}" if scope else ""),
        scope=scope,
        period=None,
        total_concept="",
        total_label="전체 항목",
        reason=reason,
    )
