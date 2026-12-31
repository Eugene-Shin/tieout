"""보고서 본문의 재무제표 금액이 첨부된 감사보고서의 재무제표와 같은지 본다.

사업보고서에는 감사 결과가 반영된 재무제표를 실어야 한다. 감사보고서의 칸에는 항목 이름이 붙어 있지
않아 행의 이름으로 잇는다. 이름이 같아도 담은 범위가 다를 수 있으므로, 한 기간의 금액이 맞아 같은
항목임이 확인된 행에서만 다른 기간의 차이를 불일치로 본다.
"""

from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import replace
from decimal import Decimal

from worker.parsing.audited import YEARS, AuditedRow, AuditedStatements
from worker.parsing.body import Statement
from worker.parsing.model import SourceLocation
from worker.parsing.statements import FilingStatements, PrintedRow
from worker.parsing.table import PER_SHARE
from worker.verifier.audited_table import (
    OPPOSITE,
    Pair,
    Relation,
    Table,
    Year,
    compare,
    compared_tables,
    pair_of,
    unverifiable,
)
from worker.verifier.coverage import with_coverage
from worker.verifier.finding import Cause, Evidence, Finding, Recalculation, Verdict
from worker.verifier.interval import Interval, total
from worker.verifier.pairing import (
    cell_at,
    is_unreadable,
    plain_name,
    swapped_label,
)
from worker.verifier.rule import Rule
from worker.verifier.table_shift import is_opposite_amount, shift_finding, table_shifts

_ZERO = Decimal(0)
_BLANK_HEADING = (
    "감사보고서의 이 줄은 빈칸이고, 아래 세부 금액의 합으로도 본문 금액을 확인하지 못함"
)
_UNREADABLE_PART = "감사보고서의 이 줄은 빈칸이고, 아래에 읽을 수 없는 금액이 있어 더하지 못함"

type _Judgement = tuple[Verdict, str, Cause | None]


def verify_audited_amounts(
    rule: Rule, statements: FilingStatements | None, audited: AuditedStatements | None
) -> tuple[Finding, ...]:
    """재무상태표, 손익계산서, 현금흐름표의 당기와 전기 금액을 비교한다."""
    findings: list[Finding] = []
    for table in compared_tables(rule, statements, audited):
        if isinstance(table, Finding):
            findings.append(table)
            continue
        rows = [
            f
            for i, row in enumerate(table.printed)
            for f in with_coverage(table, row, tuple(_verify_row(table, i, row)))
        ]
        findings.extend(_folded(table, rows))
    return tuple(findings)


def unlinked_rows(table: Table) -> tuple[int, ...]:
    """감사보고서에서 같은 항목을 찾지 못한 본문 줄의 번호. 비교할 금액이 있는 줄만 센다."""
    return tuple(
        i
        for i, row in enumerate(table.printed)
        if i not in table.pairs and any(c.value for c in row.cells if c.years_ago < YEARS)
    )


def verify_linked(table: Table, index: int, audited: AuditedRow) -> tuple[Finding, ...]:
    """모델이 이은 두 줄의 금액을 비교한다. 이은 것이 틀릴 수 있어 "오류"로 판정하지 않는다."""
    row = table.printed[index]
    pair = pair_of(row, audited)
    linked = replace(
        table,
        pairs={**table.pairs, index: pair},
        unpaired=[other for other in table.unpaired if other is not audited],
        mismatch=Verdict.POSSIBLE if table.mismatch is Verdict.ERROR else table.mismatch,
    )
    years = pair.years.values()
    if [year.relation for year in years].count(Relation.DIFFERENT) == YEARS:
        reason = "당기와 전기 모두 달라 같은 항목인지 금액으로 확인되지 않음"
        found = [
            compare(linked, pair, year, Verdict.REVIEW, reason, Cause.COVERAGE) for year in years
        ]
    else:
        found = list(_verify_row(linked, index, row))
    if not found:
        found = [unverifiable(linked, row, None, "두 줄에 함께 금액이 적힌 기간이 없음")]
    return tuple(
        replace(f, reason=f"모델이 이은 항목(감사보고서 {audited.label}). {f.reason}")
        for f in found
    )


def _folded(table: Table, findings: list[Finding]) -> list[Finding]:
    """표 전체의 단위나 범위가 다르면 줄별 지적을 하나로 묶는다. 판정은 가장 무거운 것이다."""
    for shift in table_shifts(table):
        lines = {pair.printed.line for pair in shift.lines}
        period = shift.lines[0].years[shift.year].printed.period
        same = [
            f
            for f in findings
            if f.cause and f.period == period and f.evidence[0].location.line in lines
        ]
        verdict = min((f.verdict for f in same), key=list(Verdict).index, default=Verdict.REVIEW)
        findings = [f for f in findings if f not in same]
        findings.append(shift_finding(table, shift, verdict))
    return findings


# ── 판정 ──────────────────────────────────────────────────


def _verify_row(table: Table, index: int, row: PrintedRow) -> Iterator[Finding]:
    pair = table.pairs.get(index)
    if pair is None:
        if any(cell.value for cell in row.cells if cell.years_ago < YEARS):
            yield unverifiable(table, row, None, "감사보고서에서 같은 항목을 찾지 못함")
        return
    if not any(year.printed.text for year in pair.years.values()):
        if any(year.audited.value for year in pair.years.values()):
            yield unverifiable(table, row, None, "보고서 본문의 이 줄에는 금액이 적혀 있지 않음")
        return
    relations = [year.relation for year in pair.years.values()]
    differ_always = relations.count(Relation.DIFFERENT) == YEARS
    if differ_always and _is_repeated(table, row) and not _swapped_with(table, pair):
        reason = "이름이 같은 항목이 여러 개라 감사보고서의 어느 항목인지 알 수 없음"
        yield unverifiable(table, row, None, reason)
        return
    for number, year in pair.years.items():
        if year.relation is Relation.EMPTY:
            continue
        if year.relation is Relation.UNREADABLE:
            yield unverifiable(table, row, year, _unreadable_reason(year))
            continue
        if year.relation is Relation.DIFFERENT and _is_heading(pair):
            parts, problem = _parts_below(table, pair)
            if parts:
                yield _compare_sum(table, pair, number, parts)
                continue
            if not year.audited.text:
                yield unverifiable(table, row, year, problem)
                continue
        others = [y.relation for n, y in pair.years.items() if n != number]
        judgement = _judge(table, pair, number, others[0] if others else Relation.EMPTY)
        yield compare(table, pair, year, *judgement)


def _judge(table: Table, pair: Pair, number: int, other: Relation) -> _Judgement:
    year = pair.years[number]
    if year.relation is Relation.SAME:
        return Verdict.CONSISTENT, "감사보고서의 금액과 같음", None
    if year.relation is Relation.OPPOSITE:
        if other is Relation.SAME:
            reason = "감사보고서의 금액과 부호만 반대임. 다른 기간에는 부호까지 같음"
            return table.mismatch, reason, Cause.SIGN
        # 비용을 양수로 적을지 음수로 적을지는 표마다 다르다.
        reason = "감사보고서의 금액과 크기가 같음. 부호를 적는 방식이 다름"
        return Verdict.CONSISTENT, reason, None
    if other is Relation.DIFFERENT and (name := _swapped_with(table, pair)):
        reason = (
            f"감사보고서의 다른 항목({name}) 금액과 두 기간 모두 같음. "
            "두 문서 모두 두 항목을 담은 소계가 맞아 항목 이름이 바뀌어 적힌 것일 수 있음"
        )
        # 이름만으로 이은 줄은 다른 항목일 수 있어 등급과 관계없이 오류로 확정하지 않는다.
        return Verdict.POSSIBLE, reason, Cause.LABEL
    if other is Relation.DIFFERENT:
        reason = "당기와 전기 모두 감사보고서와 다름. 이름이 같아도 담은 범위가 다를 수 있음"
        return Verdict.REVIEW, reason, Cause.COVERAGE
    if other not in (Relation.SAME, Relation.OPPOSITE):
        reason = "감사보고서와 다르지만 다른 기간에 맞는 금액이 없어 같은 항목인지 확인되지 않음"
        return Verdict.REVIEW, reason, Cause.COVERAGE
    return _judge_confirmed(table, pair, number, other)


def _judge_confirmed(table: Table, pair: Pair, number: int, other: Relation) -> _Judgement:
    """다른 기간의 금액이 맞아 같은 항목임이 확인된 경우."""
    year = pair.years[number]
    mismatch = table.mismatch
    reason = "다른 기간에는 감사보고서와 맞는데 이 기간에는 다름"
    difference = abs(_oriented_difference(year, other))
    if (
        year.printed.text
        and not PER_SHARE.search(pair.printed.label)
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
            and there.relation is Relation.DIFFERENT
            and abs(total((there.difference, year.difference))) <= year.tolerance
        ):
            reason = f"{reason}. {moved.printed.label} 항목과 분류가 달라진 금액일 수 있음"
            return mismatch, reason, Cause.AMOUNT
    if is_opposite_amount(table, pair, number):
        reason = f"{reason}. {OPPOSITE[table.scope]} 감사보고서의 같은 항목 금액과 같음"
        return mismatch, reason, Cause.SCOPE
    return mismatch, reason, Cause.AMOUNT


def _oriented_difference(year: Year, other: Relation) -> Decimal:
    """부호를 적는 방식이 다른 줄이면 감사보고서의 부호를 뒤집어 뺀다."""
    if other is Relation.OPPOSITE:
        return total((year.printed.value or _ZERO, year.audited.value or _ZERO))
    return year.difference


def _line_of(table: Table, pair: Pair, number: int, difference: Decimal) -> str | None:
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


def _is_itemized(table: Table, pair: Pair, number: int) -> bool:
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


def _is_heading(pair: Pair) -> bool:
    """감사보고서가 두 기간 모두 금액을 적지 않은 줄인지."""
    cells = [cell for cell in pair.audited.cells if cell]
    return not any(cell.value or is_unreadable(cell) for cell in cells)


def _parts_below(table: Table, pair: Pair) -> tuple[Sequence[AuditedRow], str]:
    """제목 줄 바로 아래부터 더해 본문 금액과 모든 기간이 맞는 줄들. 없으면 비우고 이유를 적는다.

    세부 줄이 어디까지인지는 표에 적혀 있지 않아, 한 줄씩 더해 가며 맞는 곳을 찾는다.
    """
    # 본문의 같은 줄과 금액이 다른 줄은 더하지 않는다. 그 줄의 차이가 제목 줄의 근거가 될 수 없다.
    differing = {
        other.audited.line
        for other in table.pairs.values()
        if any(y.relation in (Relation.DIFFERENT, Relation.OPPOSITE) for y in other.years.values())
    }
    parts: list[AuditedRow] = []
    i = next(i for i, row in enumerate(table.audited) if row is pair.audited) + 1
    while i < len(table.audited):
        row = table.audited[i]
        if not _is_readable(row):
            return (), _UNREADABLE_PART
        if any(cell and cell.value for cell in row.cells):
            if row.line in differing:
                break
            parts.append(row)
            if all(
                abs(total((year.printed.value or _ZERO, *(-v for v in _values(parts, number)))))
                <= year.tolerance * len(parts)
                for number, year in pair.years.items()
            ):
                return parts, ""
        i = _after_children(table.audited, i)
    return (), _BLANK_HEADING


def _after_children(rows: Sequence[AuditedRow], index: int) -> int:
    """바로 아래 줄들을 더한 소계이면 그 줄들을 건너뛴 자리. 아니면 다음 줄."""
    row = rows[index]
    if not any(cell and cell.value for cell in row.cells):
        return index + 1
    unit = Interval.of(_ZERO, row.precision).half_width * 2
    children: list[AuditedRow] = []
    for i in range(index + 1, len(rows)):
        if not _is_readable(rows[i]):
            break
        if not any(cell and cell.value for cell in rows[i].cells):
            continue
        children.append(rows[i])
        if all(
            abs(total((*_values([row], n), *(-v for v in _values(children, n)))))
            <= unit * len(children)
            for n in range(YEARS)
        ):
            return i + 1
    return index + 1


def _is_readable(row: AuditedRow) -> bool:
    return not any(cell and is_unreadable(cell) for cell in row.cells)


def _values(rows: Sequence[AuditedRow], number: int) -> list[Decimal]:
    return [(cell.value if (cell := row.cells[number]) else None) or _ZERO for row in rows]


def _compare_sum(table: Table, pair: Pair, number: int, parts: Sequence[AuditedRow]) -> Finding:
    """감사보고서의 세부 줄을 더한 금액과 나란히 적은 결과."""
    year = pair.years[number]
    reason = "감사보고서의 이 줄에는 금액이 없고, 아래 세부 금액을 더하면 같음"
    found = compare(table, pair, year, Verdict.CONSISTENT, reason, None)
    values = _values(parts, number)
    printed, computed = year.printed.value or _ZERO, total(values)
    names = " + ".join(part.label for part in parts)
    return replace(
        found,
        recalculation=Recalculation(
            reported=printed,
            computed=computed,
            difference=total((printed, -computed)),
            tolerance=year.tolerance * len(parts),
            expression=f"감사보고서 {names} = {computed:,f}",
        ),
        evidence=(
            found.evidence[0],
            *(
                Evidence(
                    pair.printed.concept,
                    f"감사보고서 {part.label}",
                    Decimal(1),
                    value,
                    SourceLocation(table.audited_file, part.line, ""),
                )
                for part, value in zip(parts, values, strict=True)
            ),
        ),
    )


def _is_taxed_apart(table: Table, pair: Pair) -> bool:
    """기타포괄손익에 속한 줄이고, 한 문서에만 기타포괄손익의 법인세효과 줄이 있는지."""
    if table.statement is not Statement.PROFIT_OR_LOSS or PER_SHARE.search(pair.printed.label):
        return False
    found: list[bool] = []
    for rows, mine in ((table.printed, pair.printed), (table.audited, pair.audited)):
        names = [plain_name(row.label) for row in rows]
        start = next((i for i, name in enumerate(names) if name.startswith("기타포괄손익")), None)
        if start is None or not any(row is mine for row in rows[start + 1 :]):
            return False
        found.append(any("법인세" in name for name in names[start + 1 :]))
    return found[0] != found[1]


def _is_repeated(table: Table, row: PrintedRow) -> bool:
    name = plain_name(row.label)
    return any(
        Counter(plain_name(other.label) for other in rows)[name] > 1
        for rows in (table.printed, table.audited)
    )


def _swapped_with(table: Table, pair: Pair) -> str | None:
    """두 기간 모두 감사보고서의 다른 줄과 금액이 서로 바뀌어 있으면 그 줄의 이름."""
    return swapped_label(table.printed, table.audited, pair.printed, pair.audited)


def _unreadable_reason(year: Year) -> str:
    if is_unreadable(year.printed):
        return f"보고서 본문의 금액을 읽을 수 없음: {year.printed.text}"
    return f"감사보고서의 금액을 읽을 수 없음: {year.audited.text}"
