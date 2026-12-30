"""종전 기준과 제1118호의 차이를 적은 조정표를 다시 더하고 손익계산서와 비교한다."""

from collections.abc import Callable, Iterable, Sequence
from decimal import Decimal
from itertools import accumulate, islice

from worker.parsing.model import Period, Scope, XbrlReport
from worker.parsing.notes import FilingNotes
from worker.verifier.calculation import (
    MISMATCH_VERDICT,
    Unusable,
    amount_of,
    statement_facts,
    sum_expression,
)
from worker.verifier.finding import Cause, Evidence, Finding, Recalculation, Verdict
from worker.verifier.interval import sum_intervals, total
from worker.verifier.reconciliation_table import (
    Entry,
    LineItem,
    ProfitTable,
    Unreadable,
    line_items,
    profit_tables,
)
from worker.verifier.rule import Rule
from worker.verifier.standard import OPERATING_PROFIT

_PROFIT_TABLE = "종전 기준 영업손익 조정표"
_LINE_TABLE = "손익계산서 항목별 조정표"
_NO_PROFIT_TABLE = "종전 기준 영업손익과의 조정표를 찾지 못함"
_ONE, _MINUS = Decimal(1), Decimal(-1)


def verify_profit_reconciliations(
    report: XbrlReport, rule: Rule, notes: FilingNotes | None
) -> tuple[Finding, ...]:
    """제1118호의 영업손익 + 조정 항목 = 종전 기준의 영업손익."""
    return _verify(
        report,
        rule,
        notes,
        _PROFIT_TABLE,
        _NO_PROFIT_TABLE,
        lambda scope: profit_tables(report, notes, scope),
        lambda found: _verify_profit(rule, found),
    )


def verify_profit_statements(
    report: XbrlReport, rule: Rule, notes: FilingNotes | None
) -> tuple[Finding, ...]:
    """조정표에 적은 제1118호의 영업손익 = 손익계산서의 영업손익."""
    return _verify(
        report,
        rule,
        notes,
        f"손익계산서 ↔ {_PROFIT_TABLE}",
        _NO_PROFIT_TABLE,
        lambda scope: profit_tables(report, notes, scope),
        lambda found: _verify_statement(report, rule, found),
    )


def verify_line_items(
    report: XbrlReport, rule: Rule, notes: FilingNotes | None
) -> tuple[Finding, ...]:
    """손익계산서 항목마다 종전 금액 + 조정 = 새 금액."""
    return _verify(
        report,
        rule,
        notes,
        _LINE_TABLE,
        f"{_LINE_TABLE}를 찾지 못함",
        lambda scope: line_items(report, notes, scope),
        lambda found: _verify_line(rule, found),
    )


def _verify[T: (ProfitTable, LineItem)](
    report: XbrlReport,
    rule: Rule,
    notes: FilingNotes | None,
    statement: str,
    absent: str,
    read: Callable[[Scope], Sequence[T | Unreadable]],
    judge: Callable[[T], Finding],
) -> tuple[Finding, ...]:
    findings: list[Finding] = []
    for scope in rule.applies_to.scopes:
        tables = read(scope)
        # XBRL이 없으면 주석이 있는 쪽만 그 회사가 내는 재무제표로 본다.
        is_present = bool(statement_facts(report, scope)) or any(
            table.scope is scope for table in (notes.tables if notes else ())
        )
        if not tables and is_present:
            findings.append(_not_verifiable(rule, statement, scope, None, absent))
        for found in tables:
            if isinstance(found, Unreadable):
                findings.append(_not_verifiable(rule, statement, scope, found.period, found.reason))
            else:
                findings.append(judge(found))
    return tuple(findings) or (_not_verifiable(rule, statement, None, None, absent),)


def _verify_profit(rule: Rule, table: ProfitTable) -> Finding:
    new, old = table.new, table.old
    # 세부 줄과 그 합계를 함께 더하면 같은 조정을 두 번 센다. 합계만 적은 표는 합계를 쓴다.
    parts = table.adjustments or table.subtotals
    # 종전 금액에서 시작하거나 조정의 부호를 반대로 적은 표도 있다.
    for base, target in ((new, old), (old, new)):
        if _adds_up(base, parts, target):
            reason = "조정 항목을 더하면 두 영업손익의 차이와 허용 오차 안에서 맞음"
            return _sum_finding(rule, table, base, parts, target, reason)
    if not parts:
        reason = "두 영업손익은 다른데 조정 항목을 찾지 못함"
        return _not_verifiable(rule, _PROFIT_TABLE, table.scope, table.period, reason)
    if not _is_flat(table):
        reason = "중간 합계로 보이는 줄이 있어 더할 줄을 확실히 정할 수 없음"
        return _not_verifiable(rule, _PROFIT_TABLE, table.scope, table.period, reason)
    base, target = min(
        ((new, old), (old, new)), key=lambda ends: abs(_difference(ends[0], parts, ends[1]))
    )
    reason = "조정 항목을 더한 금액이 두 영업손익의 차이와 허용 오차를 넘어 다름"
    cause = Cause.AMOUNT
    if flipped := _reversed(base, parts, target):
        reason = f"{reason}. '{flipped.label}'의 부호를 반대로 하면 맞음"
        # 본문의 표를 읽었으면 XBRL 입력의 문제가 아니다.
        cause = Cause.SIGN if table.is_tagged else Cause.AMOUNT
    return _sum_finding(rule, table, base, parts, target, reason, cause)


def _is_flat(table: ProfitTable) -> bool:
    """더할 줄이 분명한지. 합계 줄이 있으면 세부 줄을 모두 더한 것 하나뿐이어야 한다."""
    parts = table.adjustments
    if not parts:
        return len(table.subtotals) == 1
    if table.subtotals:
        whole = sum_intervals(part.interval for part in parts)
        if len(table.subtotals) > 1 or not table.subtotals[0].interval.overlaps(whole):
            return False
    return not any(_adds_neighbours(parts, i) for i in range(len(parts)))


def _adds_neighbours(parts: Sequence[Entry], i: int) -> bool:
    """이름에 합계라는 말이 없어도, 바로 위나 아래의 줄들을 더한 금액이면 합계일 수 있다."""
    if not parts[i].value:
        return False
    for side in (parts[:i][::-1], parts[i + 1 :]):
        sums = accumulate((e.interval for e in side), lambda a, b: sum_intervals((a, b)))
        # 한 줄과 금액이 같은 것만으로는 합계라고 보지 않는다.
        if any(parts[i].interval.overlaps(run) for run in islice(sums, 1, None)):
            return True
    return False


def _place(statement: str, scope: Scope | None) -> str:
    """결과 화면이 같은 줄을 모으는 이름이라 연결과 별도를 나눠 적는다."""
    return statement + (f" - {scope}" if scope else "")


def _adds_up(base: Entry, parts: Iterable[Entry], target: Entry) -> bool:
    return target.interval.overlaps(sum_intervals(e.interval for e in (base, *parts)))


def _difference(base: Entry, parts: Iterable[Entry], target: Entry) -> Decimal:
    return total((target.value, -base.value, *(-part.value for part in parts)))


def _reversed(base: Entry, parts: Sequence[Entry], target: Entry) -> Entry | None:
    """부호를 반대로 하면 합계가 맞는 조정 항목."""
    for i, part in enumerate(parts):
        rest = sum_intervals(e.interval for e in (base, *parts[:i], *parts[i + 1 :]))
        flipped = sum_intervals((rest, part.interval.scaled(_MINUS)))
        if part.value and target.interval.overlaps(flipped):
            return part
    return None


def _verify_line(rule: Rule, line: LineItem) -> Finding:
    # 비용을 양수로 적고 조정은 이익의 증감으로 적은 표에서는 조정을 빼야 맞는다.
    negated = sum_intervals(
        (line.old.interval, *(part.interval.scaled(_MINUS) for part in line.adjustments))
    )
    if _adds_up(line.old, line.adjustments, line.new):
        reason = "종전 금액에 조정을 더하면 새 금액과 허용 오차 안에서 맞음"
        return _sum_finding(rule, line, line.old, line.adjustments, line.new, reason)
    if line.new.interval.overlaps(negated):
        reason = "종전 금액에서 조정을 빼면 새 금액과 허용 오차 안에서 맞음"
        return _sum_finding(rule, line, line.old, line.adjustments, line.new, reason, weight=_MINUS)
    reason = "종전 금액에 조정을 더한 금액이 새 금액과 허용 오차를 넘어 다름"
    return _sum_finding(rule, line, line.old, line.adjustments, line.new, reason, Cause.AMOUNT)


def _sum_finding(
    rule: Rule,
    table: ProfitTable | LineItem,
    base: Entry,
    parts: Sequence[Entry],
    target: Entry,
    reason: str,
    cause: Cause | None = None,
    weight: Decimal = _ONE,
) -> Finding:
    weighted = [(_ONE, base), *((weight, part) for part in parts)]
    computed = total(sign * entry.value for sign, entry in weighted)
    half_widths = (entry.interval.half_width for entry in (target, base, *parts))
    return Finding(
        rule_id=rule.id,
        rule_version=rule.version,
        verdict=MISMATCH_VERDICT[rule.tier] if cause else Verdict.CONSISTENT,
        statement=_place(
            _LINE_TABLE if isinstance(table, LineItem) else _PROFIT_TABLE, table.scope
        ),
        scope=table.scope,
        period=table.period,
        total_concept=target.concept,
        total_label=table.label if isinstance(table, LineItem) else target.label,
        reason=reason,
        recalculation=Recalculation(
            reported=target.value,
            computed=computed,
            difference=total((target.value, -computed)),
            tolerance=total(half_widths),
            expression=sum_expression([(sign, entry.value) for sign, entry in weighted], computed),
        ),
        evidence=(_evidence(target), *(_evidence(entry, sign) for sign, entry in weighted)),
        cause=cause,
    )


def _verify_statement(report: XbrlReport, rule: Rule, table: ProfitTable) -> Finding:
    name, scope, period = f"손익계산서 ↔ {_PROFIT_TABLE}", table.scope, table.period
    if period is None:
        reason = "조정표가 어느 기간의 것인지 알 수 없음"
        return _not_verifiable(rule, name, scope, None, reason)
    facts = statement_facts(report, scope).get((OPERATING_PROFIT, period, table.unit), ())
    try:
        reported = amount_of(facts)
    except Unusable as problem:
        return _not_verifiable(rule, name, scope, period, str(problem))
    if reported is None:
        reason = "손익계산서에 제1118호의 영업손익이 없음"
        return _not_verifiable(rule, name, scope, period, reason, (OPERATING_PROFIT,))
    verdict, cause = Verdict.CONSISTENT, None
    reason = "손익계산서와 조정표의 영업손익이 허용 오차 안에서 같음"
    if not reported.interval.overlaps(table.new.interval):
        verdict, cause = MISMATCH_VERDICT[rule.tier], Cause.AMOUNT
        reason = "손익계산서와 조정표의 영업손익이 허용 오차를 넘어 다름"
        if reported.interval.overlaps(table.new.interval.scaled(_MINUS)):
            cause = Cause.SIGN
            reason = "두 금액이 부호만 다름. XBRL 부호 표시의 문제일 수 있음"
    label = report.label(OPERATING_PROFIT)
    own = Evidence(OPERATING_PROFIT, label, _ONE, reported.value, reported.fact.location)
    return Finding(
        rule_id=rule.id,
        rule_version=rule.version,
        verdict=verdict,
        statement=_place(name, scope),
        scope=scope,
        period=period,
        total_concept=OPERATING_PROFIT,
        total_label="영업손익",
        reason=reason,
        recalculation=Recalculation(
            reported=reported.value,
            computed=table.new.value,
            difference=total((reported.value, -table.new.value)),
            tolerance=total((reported.interval.half_width, table.new.interval.half_width)),
            expression=f"조정표 {table.new.value:,f}",
        ),
        evidence=(own, _evidence(table.new)),
        cause=cause,
    )


def _evidence(entry: Entry, weight: Decimal = _ONE) -> Evidence:
    return Evidence(entry.concept, entry.label, weight, entry.value, entry.location)


def _not_verifiable(
    rule: Rule,
    statement: str,
    scope: Scope | None,
    period: Period | None,
    reason: str,
    missing: tuple[str, ...] = (),
) -> Finding:
    return Finding(
        rule_id=rule.id,
        rule_version=rule.version,
        verdict=Verdict.NOT_VERIFIABLE,
        statement=_place(statement, scope),
        scope=scope,
        period=period,
        total_concept="",
        total_label=statement,
        reason=reason,
        missing=missing,
    )
