"""모델에 물을 주석 자리와, 모델이 이은 자리의 비교."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from tests.notes_builder import build_notes, paragraph, statement, table, unit
from tests.verifier.test_note_amount import LABELS, ROLE
from tests.xbrl_builder import ROOT, SEPARATE, FactSpec, RelationSpec, ReportSpec, build
from worker.parsing.notes import load_notes
from worker.parsing.xbrl import load_report
from worker.verifier.finding import Verdict
from worker.verifier.note_amount import read_amounts, verify_linked
from worker.verifier.note_link import (
    NoteSpot,
    NoteTables,
    amounts_of,
    compared_notes,
    note_spots,
    spots_to_ask,
)
from worker.verifier.rule import Rule, Tier, load_rules

STOCK = "ifrs-full_Inventories"
END = date(2025, 12, 31)


@pytest.fixture
def rule() -> Rule:
    (found,) = [r for r in load_rules(ROOT) if r.id == "note-amount"]
    return found


def spots(tmp_path: Path, *blocks: str) -> tuple[NoteSpot, ...]:
    notes = load_notes(build_notes(tmp_path / "b.zip", paragraph("1. 물건"), unit(), *blocks))
    return note_spots(a for t in notes.tables for a in read_amounts(t, END))


def compared(tmp_path: Path, rule: Rule, years: tuple[int, ...], *blocks: str) -> list[NoteTables]:
    facts = [
        FactSpec(STOCK, f"{3000003 - (2025 - year) * 500000}", "0", SEPARATE, f"{year}-12-31")
        for year in years
    ]
    spec = ReportSpec(
        facts,
        [RelationSpec("ifrs-full_Total", {STOCK: "1"}, ROLE)],
        roles={ROLE: "[D210005] 재무상태표 - 별도 | Statement"},
        labels=LABELS,
    )
    report = load_report(build(tmp_path / "r.zip", spec))
    notes = load_notes(
        build_notes(tmp_path / "b.zip", statement(facts), paragraph("1. 물건"), unit(), *blocks)
    )
    return list(compared_notes(report, rule, notes))


def split(year: str, *amounts: str) -> str:
    return (
        paragraph(f"({year})") + unit() + table([("구분", "금액")], *(("물건", a) for a in amounts))
    )


def test_two_tables_for_two_years_are_one_place(tmp_path: Path) -> None:
    (spot,) = spots(
        tmp_path,
        split("당기말", "3,000,003"),
        split("전기말", "2,000,002"),
        split("전전기말", "1,000,001"),
    )
    assert spot.matching_years({0: Decimal(3000003), 1: Decimal(-2000002)}) == (0, 1)
    assert spot.matching_years({0: Decimal(3000003), 1: Decimal(5)}) == (0,)


def test_repeated_tables_are_not_guessed(tmp_path: Path) -> None:
    current = split("당기말", "3,000,003")
    assert spots(tmp_path, current, current, split("전기말", "2,000,002")) == ()


def test_small_amounts_are_not_a_reason_to_ask(tmp_path: Path) -> None:
    small = table([("구분", "당기말", "전기말")], ("물건", "300", "200"))
    assert spots_to_ask({0: Decimal(300), 1: Decimal(200)}, spots(tmp_path, small)) == ()


def test_an_expired_rule_compares_nothing(tmp_path: Path, rule: Rule) -> None:
    expired = rule.model_copy(update={"valid_to": date(2026, 12, 31)})
    assert compared(tmp_path, expired, (2030,)) == []


def test_a_linked_place_is_never_an_error(tmp_path: Path, rule: Rule) -> None:
    rows = table([("구분", "당기말", "전기말")], ("물건", "3,100,003", "2,000,002"))
    (tables,) = compared(tmp_path, rule.model_copy(update={"tier": Tier.B}), (2025,), rows)
    (spot,) = note_spots(tables.amounts)
    (item,) = tables.unlinked
    linked = spot.amounts.values()
    (found,) = verify_linked(
        tables.rule, tables.scope, "b.xml", item, tables.items, linked, tables.amounts
    )
    # 본문에 전기 금액이 없으면 당기만 비교한다.
    assert found.verdict is Verdict.POSSIBLE


def test_without_a_document_nothing_is_compared(tmp_path: Path, rule: Rule) -> None:
    report = load_report(build(tmp_path / "r.zip", ReportSpec([FactSpec(STOCK, "1")], [])))
    assert list(compared_notes(report, rule, None)) == []


def linked(tmp_path: Path, rule: Rule, *rows: tuple[str, str, str]) -> list[Verdict]:
    """전기에만 맞는 첫 줄을 모델이 재고자산에 이었을 때의 판정."""
    grid = table([("구분", "당기말", "전기말")], *rows)
    (tables,) = compared(tmp_path, rule, (2025, 2024), grid)
    (item,) = tables.unlinked
    (spot, *_) = spots_to_ask(amounts_of(item), note_spots(tables.amounts))
    assert spot.table.number == 1
    assert spot.names == (rows[0][0],)
    found = verify_linked(
        rule, tables.scope, "b.xml", item, tables.items, spot.amounts.values(), tables.amounts
    )
    return [f.verdict for f in found]


def test_the_other_period_is_compared(tmp_path: Path, rule: Rule) -> None:
    assert linked(tmp_path, rule, ("물건", "3,100,003", "2,500,003")) == [
        Verdict.POSSIBLE,
        Verdict.CONSISTENT,
    ]


def test_an_explained_difference_needs_a_review(tmp_path: Path, rule: Rule) -> None:
    rows = (("물건", "3,100,003", "2,500,003"), ("맡긴 것", "100,000", "-"))
    assert linked(tmp_path, rule, *rows) == [Verdict.REVIEW, Verdict.CONSISTENT]


def test_a_year_missing_from_the_statement_is_skipped(tmp_path: Path, rule: Rule) -> None:
    grid = table([("구분", "당기말", "전기말")], ("물건", "3,000,003", "2,000,002"))
    (tables,) = compared(tmp_path, rule, (2025,), grid)
    (item,) = tables.unlinked
    (spot,) = spots_to_ask(amounts_of(item), note_spots(tables.amounts))
    found = verify_linked(
        rule, tables.scope, "b.xml", item, tables.items, spot.amounts.values(), tables.amounts
    )
    assert [f.verdict for f in found] == [Verdict.CONSISTENT]


def test_same_years_compare_a_zero(tmp_path: Path) -> None:
    (spot, _) = spots(tmp_path, *place(("물건", "3,000,003", "-"), ("견본", "70,007", "80,008")))
    assert spot.same_years({0: Decimal(3000003), 1: Decimal(0)}) == (0, 1)
    assert spot.same_years({0: Decimal(3000003), 1: Decimal(5)}) == (0,)
    assert spot.same_years({0: Decimal(3000003)}) == (0,)
    # 0끼리 같은 것만으로는 같은 항목으로 보지 않는다.
    assert spot.same_years({0: Decimal(5), 1: Decimal(0)}) == ()


def test_only_a_total_may_differ_by_more_than_a_unit(tmp_path: Path) -> None:
    rows = [("가", "1,000,001", "1,000,001"), ("나", "2,000,002", "1,000,001")]
    found = spots(tmp_path, *place(*rows, ("합계", "3,000,003", "2,000,002")))
    near = {0: Decimal(3000005), 1: Decimal(2000002)}
    assert found[2].same_years(near) == (0, 1)
    assert found[1].same_years({0: Decimal(2000004), 1: Decimal(1000001)}) == (1,)


def test_the_whole_is_the_only_row_with_an_amount(tmp_path: Path) -> None:
    row, empty = ("물건", "3,000,003", "2,000,002"), ("견본", "-", "-")
    assert spots(tmp_path, *place(row, empty))[0].is_whole
    assert spots(tmp_path, *place(row, empty, ("합계", *row[1:])))[0].is_whole
    assert not spots(tmp_path, *place(row, ("견본", "-", "80,008")))[0].is_whole
    header = [("구분", "당기말", "전기말"), ("구분", "담보", "담보")]
    blocks = (unit(), table(header, row, empty))
    assert not spots(tmp_path, *blocks)[0].is_whole


def place(*rows: tuple[str, str, str]) -> tuple[str, str]:
    return unit(), table([("구분", "당기말", "전기말")], *rows)
