"""XBRL 값과, 같은 보고서의 재무제표에 적힌 금액이 같은지 본다.

금액 칸에 XBRL 항목과 컨텍스트 이름이 적혀 있어 이름을 추측하지 않고 잇는다. 어느 쪽이 맞는지는
이 비교만으로 알 수 없어, 감사보고서에 같은 항목이 있으면 그 금액이 어느 쪽과 같은지 덧붙인다.
"""

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from worker.parsing.audited import YEARS, AuditedRow, AuditedStatements
from worker.parsing.body import Statement
from worker.parsing.model import Fact, Period, Precision, Scope, SourceLocation, XbrlReport
from worker.parsing.statements import FilingStatements, PrintedCell, PrintedRow
from worker.verifier.calculation import (
    MISMATCH_VERDICT,
    SCOPE_AXIS,
    SCOPE_MEMBERS,
    Amount,
    Unusable,
    amount_of,
)
from worker.verifier.finding import Cause, Evidence, Finding, Recalculation, Verdict
from worker.verifier.interval import Interval, total
from worker.verifier.pairing import is_unreadable, pair_rows
from worker.verifier.rule import Rule

# 천원이나 백만원 단위를 잘못 적용하면 금액이 이만큼 달라진다.
_SCALES = (Decimal(1000), Decimal(1_000_000))


@dataclass(frozen=True, slots=True)
class _Place:
    rule: Rule
    statement: Statement
    scope: Scope
    file: str
    row: PrintedRow
    cell: PrintedCell
    # 감사보고서에서 같은 항목으로 찾은 행과 그 파일.
    audited: tuple[AuditedRow, str] | None
    # XBRL 값과 부호를 반대로 보여 주는 칸인지. None은 알 수 없음.
    negated: bool | None

    @property
    def label(self) -> str:
        return self.row.label if self.cell.period else f"{self.row.label} / {self.cell.column}"


class _Facts:
    """항목과 컨텍스트, 또는 항목과 기간으로 XBRL 값을 찾는다."""

    def __init__(self, report: XbrlReport) -> None:
        self._by_context: dict[tuple[str, str], list[Fact]] = defaultdict(list)
        self._by_period: dict[tuple[str, Scope, Period], list[Fact]] = defaultdict(list)
        scopes = {frozenset({(SCOPE_AXIS, m)}): scope for scope, m in SCOPE_MEMBERS.items()}
        for fact in report.facts:
            # 재무제표의 칸에는 표준화하기 전의 이름이 적혀 있다.
            concept = fact.location.concept
            self._by_context[concept, fact.context.id].append(fact)
            if scope := scopes.get(fact.context.dimensions):
                self._by_period[concept, scope, fact.context.period].append(fact)

    def find(self, concept: str, scope: Scope, cell: PrintedCell) -> list[Fact]:
        if found := self._by_context.get((concept, cell.context_id)):
            return found
        if cell.period is None:
            return []
        # 현금흐름표의 기초·기말현금은 열이 기간이어도 XBRL에는 시점 값으로 있다.
        return self._by_period.get((concept, scope, cell.period)) or self._by_period.get(
            (concept, scope, Period(cell.period.end)), []
        )


def verify_source_amounts(
    report: XbrlReport,
    rule: Rule,
    statements: FilingStatements | None,
    audited: AuditedStatements | None,
) -> tuple[Finding, ...]:
    """재무제표 네 가지의 모든 금액 칸을 XBRL 값과 비교한다."""
    if statements is None:
        return (_whole(rule, None, None, "공시 원본이 없어 비교하지 않음"),)
    if not statements.rows and not statements.problems:
        return (_whole(rule, None, None, "XBRL 항목 이름이 붙은 재무제표를 찾지 못함"),)
    facts = _Facts(report)
    findings = [
        _whole(rule, statement, scope, f"{statement}를 읽지 못함: {problem}")
        for (statement, scope), problem in statements.problems.items()
        if scope in rule.applies_to.scopes
    ]
    fiscal_end = max((fact.context.period.end for fact in report.facts), default=None)
    if fiscal_end is not None and not rule.is_valid_on(fiscal_end):
        return (_whole(rule, None, None, "규칙의 유효기간 밖"),)
    for (statement, scope), rows in statements.rows.items():
        if scope not in rule.applies_to.scopes:
            continue
        if not any(row.concept for row in rows):
            reason = "본문의 표에 XBRL 항목 이름이 붙은 금액이 없음"
            findings.append(_whole(rule, statement, scope, reason))
            continue
        others = audited.rows.get((statement, scope), ()) if audited else ()
        pairs = pair_rows(rows, others)
        for i, row in enumerate(rows):
            pair = (others[pairs[i]], audited.files[scope]) if audited and i in pairs else None
            by_report = report.display_signs.get((scope, statement, row.concept))
            for cell in row.cells:
                # 본문의 칸에 부호 표시가 없는 공시가 있어 XBRL의 표시 방법으로 대신한다.
                negated = by_report if cell.negated is None else cell.negated
                place = _Place(rule, statement, scope, statements.file, row, cell, pair, negated)
                if finding := _verify_cell(place, facts):
                    findings.append(finding)
    return tuple(findings)


def _verify_cell(place: _Place, facts: _Facts) -> Finding | None:
    cell = place.cell
    if not place.row.concept:
        reason = "본문의 이 줄에 XBRL 항목 이름이 없음"
        return _unverifiable(place, reason) if cell.text and cell.value != 0 else None
    if is_unreadable(cell):
        return _unverifiable(place, f"재무제표에 적힌 금액을 읽을 수 없음: {cell.text}")
    try:
        reported = amount_of(facts.find(place.row.concept, place.scope, cell))
    except Unusable as problem:
        return _unverifiable(place, str(problem))
    if reported is None:
        if not cell.value:
            return None
        return _unverifiable(place, "XBRL에서 같은 항목과 기간의 값을 찾지 못함")
    if cell.value is None and not reported.value:
        return None
    shown = cell.value or Decimal(0)
    expected = -shown if place.negated else shown
    printed = Interval.of(expected, cell.precision)
    if printed.overlaps(reported.interval):
        reason = "XBRL 금액과 재무제표에 적힌 금액이 같음"
        return _finding(place, reported, expected, Verdict.CONSISTENT, reason, None)
    cause, reason = _describe(reported, expected, cell)
    if cause is Cause.SIGN and place.negated is None:
        return _unverifiable(
            place, "XBRL과 부호만 다르지만 부호를 반대로 보여 주는 항목인지 알 수 없음"
        )
    found, compared = _compare_audited(place, reported)
    if cause is Cause.COVERAGE:
        return _finding(place, reported, expected, Verdict.REVIEW, reason, cause)
    verdict = MISMATCH_VERDICT[place.rule.tier]
    return _finding(place, reported, expected, verdict, reason + compared, found or cause)


def _describe(reported: Amount, expected: Decimal, cell: PrintedCell) -> tuple[Cause, str]:
    if cell.value is None:
        return Cause.XBRL_VALUE, "XBRL에는 금액이 있지만 같은 보고서의 재무제표에는 비어 있음"
    if Interval.of(-expected, cell.precision).overlaps(reported.interval):
        return Cause.SIGN, "XBRL 금액이 같은 보고서의 재무제표에 적힌 금액과 부호만 반대임"
    for scale in _SCALES:
        shown_in = Precision(-scale.adjusted())
        if (
            reported.value == expected * scale
            and cell.precision == Precision(0)
            and reported.fact.precision == shown_in
        ):
            # DART는 XBRL에 천원 단위로 표시한 값을 천으로 나눠 보여 준다. 표의 단위는 원이라
            # 이 칸만 단위가 다르다. 금액이 다른 것은 아니다.
            reason = f"재무제표의 이 칸만 금액을 {scale:,f}으로 나눠 보여 줌. 숫자는 모두 같음"
            return Cause.COVERAGE, reason
        if reported.value in (expected * scale, expected / scale):
            reason = f"두 금액이 {scale:,f}배 차이 남. 단위를 잘못 적용한 것일 수 있음"
            return Cause.XBRL_VALUE, reason
    return Cause.XBRL_VALUE, "XBRL 금액이 같은 보고서의 재무제표에 적힌 금액과 다름"


def _compare_audited(place: _Place, reported: Amount) -> tuple[Cause | None, str]:
    """감사보고서의 금액이 어느 쪽과 같은지. 본문이 틀린 것이면 원인도 바뀐다."""
    amount = _audited_amount(place)
    if amount is None:
        return None, ""
    value, interval = amount
    cell = place.cell
    shown = Interval.of(cell.value or Decimal(0), cell.precision)
    in_xbrl = reported.interval.scaled(Decimal(-1 if place.negated else 1))
    if interval.overlaps(shown):
        return None, ". 감사보고서의 금액은 보고서 본문과 같아 XBRL 값이 잘못된 것일 수 있음"
    if interval.overlaps(in_xbrl):
        reason = ". 감사보고서의 금액은 XBRL과 같아 보고서 본문이 잘못된 것일 수 있음"
        return Cause.AMOUNT, reason
    return None, f". 감사보고서의 금액은 둘 다와 다름({value:,f})"


def _audited_amount(place: _Place) -> tuple[Decimal, Interval] | None:
    if place.audited is None or place.cell.years_ago >= YEARS:
        return None
    row = place.audited[0]
    cell = row.cells[place.cell.years_ago]
    if cell is None or cell.value is None:
        return None
    return cell.value, Interval.of(cell.value, row.precision)


def _finding(
    place: _Place,
    reported: Amount,
    expected: Decimal,
    verdict: Verdict,
    reason: str,
    cause: Cause | None,
) -> Finding:
    row, concept = place.row, place.row.concept
    evidence = [
        Evidence(concept, place.label, Decimal(1), reported.value, reported.fact.location),
        Evidence(
            concept,
            f"{place.statement} {place.label}",
            Decimal(1),
            place.cell.value or Decimal(0),
            SourceLocation(place.file, row.line, place.cell.context_id),
        ),
    ]
    amount = _audited_amount(place)
    if cause and place.audited and amount:
        other, file = place.audited
        evidence.append(
            Evidence(
                concept,
                f"감사보고서 {other.label}",
                Decimal(1),
                amount[0],
                SourceLocation(file, other.line, ""),
            )
        )
    printed = Interval.of(expected, place.cell.precision)
    return Finding(
        rule_id=place.rule.id,
        rule_version=place.rule.version,
        verdict=verdict,
        statement=f"XBRL과 {place.statement} - {place.scope}",
        scope=place.scope,
        period=reported.fact.context.period,
        total_concept=concept,
        total_label=place.label,
        reason=reason,
        recalculation=Recalculation(
            reported=reported.value,
            computed=expected,
            difference=total((reported.value, -expected)),
            tolerance=total((reported.interval.half_width, printed.half_width)),
            expression=f"재무제표에 적힌 금액 {place.cell.text or '빈칸'} = {expected:,f}",
        ),
        evidence=tuple(evidence),
        cause=cause,
    )


def _unverifiable(place: _Place, reason: str) -> Finding:
    return Finding(
        rule_id=place.rule.id,
        rule_version=place.rule.version,
        verdict=Verdict.NOT_VERIFIABLE,
        statement=f"XBRL과 {place.statement} - {place.scope}",
        scope=place.scope,
        period=place.cell.period,
        total_concept=place.row.concept,
        total_label=place.label,
        reason=reason,
    )


def _whole(rule: Rule, statement: Statement | None, scope: Scope | None, reason: str) -> Finding:
    return Finding(
        rule_id=rule.id,
        rule_version=rule.version,
        verdict=Verdict.NOT_VERIFIABLE,
        statement=f"XBRL과 {statement or '재무제표'}" + (f" - {scope}" if scope else ""),
        scope=scope,
        period=None,
        total_concept="",
        total_label="전체 항목",
        reason=reason,
    )
