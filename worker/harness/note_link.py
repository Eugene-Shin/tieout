"""코드가 주석과 잇지 못한 본문 항목을 모델에 묻고, 이은 두 자리의 금액을 코드로 비교한다.

모델에는 금액이 맞는다는 사실을 알리지 않고 주석 표의 자리와 재무제표의 모든 줄만 보여 준다.
모델이 이름만 보고 고른 줄이 금액이 맞는 바로 그 항목일 때만 이은 것으로 본다. 규칙 엔진의 판정은
그대로 두고 결과를 따로 남긴다.
"""

from collections.abc import Iterator, Sequence
from dataclasses import replace

from worker.harness.explain import Model
from worker.harness.link import Link, LinkState, ask_link
from worker.harness.mapping import note_question
from worker.harness.model import COLLECTED
from worker.parsing.body import Statement
from worker.parsing.model import Scope, XbrlReport
from worker.parsing.notes import FilingNotes
from worker.parsing.statements import FilingStatements, PrintedRow
from worker.verifier.note_amount import StatementItem, verify_linked
from worker.verifier.note_link import (
    YEARS,
    NoteSpot,
    NoteTables,
    amounts_of,
    compared_notes,
    note_spots,
    spots_to_ask,
)
from worker.verifier.rule import Rule

STATEMENTS = (Statement.FINANCIAL_POSITION, Statement.PROFIT_OR_LOSS)
_OTHER_ITEM = "모델이 고른 항목과 주석의 금액이 한 기간도 맞지 않아 잇지 않음"


def link_notes(
    rule: Rule,
    report: XbrlReport,
    statements: FilingStatements | None,
    notes: FilingNotes | None,
    model: Model,
) -> Iterator[Link]:
    if statements is None:
        return
    places = []
    for tables in compared_notes(report, rule, notes):
        spots = note_spots(tables.amounts)
        for statement in STATEMENTS:
            rows = statements.rows.get((statement, tables.scope), ())
            wanted = _rows_of(tables.unlinked, rows)
            for item in {item.concept: item for item in wanted.values()}.values():
                amounts = amounts_of(item)
                for spot in spots_to_ask(amounts, spots):
                    is_whole = len(spot.matching_years(amounts)) == YEARS
                    places.append((is_whole, tables, statement, rows, wanted, item, spot))
    # 한 기간만 맞는 자리는 이으면 불일치가 드러난다. 질문의 상한에 걸리기 전에 먼저 묻는다.
    places.sort(key=lambda place: place[0])
    failure = ""
    linked: set[tuple[Scope, Statement, str]] = set()
    asked: set[tuple[Scope, Statement, tuple[int, int]]] = set()
    for _, tables, statement, rows, wanted, item, spot in places:
        where = (tables.scope, statement)
        # 금액이 같은 항목이 둘이면 같은 자리를 두 번 만난다.
        if (*where, item.concept) in linked or (*where, spot.key) in asked:
            continue
        asked.add((*where, spot.key))
        link = _ask(tables, statement, rows, wanted, spot, model, failure)
        if link.state is LinkState.FAILED and link.reason != COLLECTED:
            # 답하지 않는 서버에 남은 자리를 되풀이해 묻지 않는다.
            failure = link.reason
        if link.state is LinkState.LINKED and link.target_index is not None:
            linked.add((*where, wanted[link.target_index].concept))
        yield link


def _rows_of(
    items: Sequence[StatementItem], rows: Sequence[PrintedRow]
) -> dict[int, StatementItem]:
    """본문 표에서 항목이 적힌 줄의 번호. XBRL 이름이 없는 옛 공시는 찾지 못한다."""
    by_name = {
        amount.fact.location.concept: item for item in items for _, amount in item.amounts.values()
    }
    return {i: by_name[row.concept] for i, row in enumerate(rows) if row.concept in by_name}


def _ask(
    tables: NoteTables,
    statement: Statement,
    rows: Sequence[PrintedRow],
    wanted: dict[int, StatementItem],
    spot: NoteSpot,
    model: Model,
    failure: str,
) -> Link:
    offered = [i for i, row in enumerate(rows) if any(cell.value for cell in row.cells)]
    question = note_question(
        spot, tables.fiscal_end, tables.scope, statement, [row.label for row in rows], offered
    )
    amount = spot.amounts[0]
    link = Link(
        statement,
        tables.scope,
        amount.place,
        amount.row.line,
        LinkState.UNCONFIRMED,
        len(offered),
        path=amount.path,
    )
    if failure:
        return replace(link, state=LinkState.FAILED, reason=failure)
    answered, number = ask_link(link, question, model)
    if number is None:
        return answered
    index = offered[number]
    chosen = replace(answered, target=rows[index].label, target_index=index)
    item = wanted.get(index)
    if item is None or not spot.matching_years(amounts_of(item)):
        return replace(chosen, state=LinkState.UNCONFIRMED, reason=_OTHER_ITEM)
    found = verify_linked(
        tables.rule,
        tables.scope,
        tables.file,
        item,
        tables.items,
        spot.amounts.values(),
        tables.amounts,
    )
    return replace(chosen, findings=found)
