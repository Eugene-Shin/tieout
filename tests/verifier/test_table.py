from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from tests.training.samples import broken, clean
from tests.xbrl_builder import (
    CONSOLIDATED,
    SEPARATE,
    FactSpec,
    RelationSpec,
    ReportSpec,
    build,
)
from worker.parsing.model import Scope
from worker.parsing.xbrl import load_report
from worker.verifier.calculation import verify_calculations
from worker.verifier.finding import Finding, Verdict
from worker.verifier.table import SumTables, calculation_rule

ASSETS, CURRENT, NONCURRENT = (
    "ifrs-full_Assets",
    "ifrs-full_CurrentAssets",
    "ifrs-full_NoncurrentAssets",
)
RELATION = RelationSpec(ASSETS, {CURRENT: "1", NONCURRENT: "1"})


def _facts(
    values: tuple[int, int, int], period: str = "2025-12-31", member: str = CONSOLIDATED
) -> list[FactSpec]:
    return [
        FactSpec(concept, str(value * 1_000_000), period=period, member=member)
        for concept, value in zip((ASSETS, CURRENT, NONCURRENT), values, strict=True)
    ]


def _latest(tmp_path: Path, facts: list[FactSpec]) -> tuple[SumTables, Finding]:
    spec = ReportSpec(facts, [RELATION], labels={ASSETS: "자산총계"})
    report = load_report(build(tmp_path / "r.zip", spec))
    findings = verify_calculations(report, calculation_rule())
    return SumTables(report), findings[-1]


def test_the_table_repeats_what_the_engine_compared(tmp_path: Path) -> None:
    facts = [
        *_facts((90, 40, 50), "2024-12-31"),
        *_facts((70, 30, 40), member=SEPARATE),
        *_facts((100, 40, 50)),
    ]
    tables, finding = _latest(tmp_path, facts)
    table = tables.of(finding)
    assert table is not None
    assert (table.scope, table.start, table.end) == (
        Scope.CONSOLIDATED,
        None,
        date(2025, 12, 31),
    )
    assert table.recalculation() == finding.recalculation
    assert table.row_ids == ("R01", "R02", "R03")
    assert [line.label for line in table.lines] == ["자산총계", CURRENT, NONCURRENT]
    assert [line.shown for line in table.lines] == [Decimal(v * 1_000_000) for v in (100, 40, 50)]
    assert [line.prior for line in table.lines] == [Decimal(v * 1_000_000) for v in (90, 40, 50)]
    assert [line.other_scope for line in table.lines] == [
        Decimal(v * 1_000_000) for v in (70, 30, 40)
    ]


def test_a_duration_is_compared_with_the_year_before(tmp_path: Path) -> None:
    facts = [
        *_facts((90, 40, 50), "2024-01-01~2024-12-31"),
        *_facts((100, 40, 50), "2025-01-01~2025-12-31"),
    ]
    tables, finding = _latest(tmp_path, facts)
    table = tables.of(finding)
    assert table is not None
    assert table.start == date(2025, 1, 1)
    assert [line.prior for line in table.lines] == [Decimal(v * 1_000_000) for v in (90, 40, 50)]


def test_a_leap_day_has_no_year_before(tmp_path: Path) -> None:
    tables, finding = _latest(tmp_path, _facts((100, 40, 50), "2024-02-29"))
    table = tables.of(finding)
    assert table is not None
    assert [line.prior for line in table.lines] == [None, None, None]
    assert table.previous() is None


def test_an_amount_in_another_unit_is_not_shown_as_the_prior_year(tmp_path: Path) -> None:
    before = [
        FactSpec(ASSETS, "7", period="2024-12-31", unit="USD"),
        FactSpec(ASSETS, "8", period="2024-12-31", nil=True),
    ]
    tables, finding = _latest(tmp_path, [*before, *_facts((100, 40, 50))])
    table = tables.of(finding)
    assert table is not None
    assert table.lines[0].prior is None


def test_no_table_without_a_recalculation(tmp_path: Path) -> None:
    tables, finding = _latest(tmp_path, _facts((100, 40, 50))[:1])
    assert finding.verdict is Verdict.NOT_VERIFIABLE
    assert tables.of(finding) is None


def test_no_table_when_it_would_not_show_what_the_engine_used(tmp_path: Path) -> None:
    """같은 항목이 두 정밀도로 보고되면 엔진은 두 구간이 겹친 곳을 쓴다. 표에는 한 값만 보인다."""
    facts = [*_facts((100, 40, 50)), FactSpec(CURRENT, "40480000", "-5")]
    tables, finding = _latest(tmp_path, facts)
    assert finding.recalculation is not None
    assert tables.of(finding) is None


def test_the_engine_judges_the_shown_values() -> None:
    assert not clean().has_error()
    assert broken().has_error()
    assert broken().recalculation().difference == Decimal(38_000_000)
    assert broken().is_computed(Decimal(1_166_000_000))
    assert not broken().is_computed(Decimal(1_204_000_000))


def test_a_table_the_engine_cannot_recalculate_is_refused() -> None:
    first, second, *rest = clean().lines
    twice = clean().model_copy(
        update={"lines": (first, second, second.model_copy(update={"shown": Decimal(1)}), *rest)}
    )
    with pytest.raises(ValueError, match="다시 계산할 수 없는"):
        twice.recalculation()


def test_quick_check_agrees_with_the_rule_engine() -> None:
    """합계를 허용 오차 언저리로 바꿔 가며 규칙 엔진의 판정과 견준다."""
    table = clean()
    results = set()
    for digits in (-6, -3, None):
        for step in range(-8, 9):
            lines = [line.model_copy(update={"decimals": digits}) for line in table.lines]
            shown = lines[0].shown + step * 500_000
            changed = table.model_copy(
                update={"lines": (lines[0].model_copy(update={"shown": shown}), *lines[1:])}
            )
            expected = changed.finding().verdict is not Verdict.CONSISTENT
            assert changed.has_error() is expected
            results.add(expected)
    assert results == {True, False}


def test_an_item_listed_twice_follows_the_rule_engine() -> None:
    table = clean()
    again = table.lines[1].model_copy(update={"shown": table.lines[1].shown * 2})
    repeated = table.model_copy(update={"lines": (*table.lines, again)})
    assert repeated.has_error() is (repeated.finding().verdict is not Verdict.CONSISTENT)
