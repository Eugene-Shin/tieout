from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from tests.xbrl_builder import ROLE, FactSpec, RelationSpec, ReportSpec, build, members, write_zip
from worker.parsing.model import Period, Precision, Scope
from worker.parsing.xbrl import XbrlFormatError, load_report

ASSETS, CURRENT, NONCURRENT = (
    "ifrs-full_Assets",
    "ifrs-full_CurrentAssets",
    "ifrs-full_NoncurrentAssets",
)


def _spec(**changes: object) -> ReportSpec:
    values: dict[str, object] = {
        "facts": [FactSpec(ASSETS, "3000000"), FactSpec(CURRENT, "1000000", "INF")],
        "relations": [RelationSpec(ASSETS, {CURRENT: "1", NONCURRENT: "1.0"})],
        "labels": {ASSETS: "자산"},
    }
    return ReportSpec(**{**values, **changes})  # type: ignore[arg-type]


def test_reads_facts_relations_and_labels(tmp_path: Path) -> None:
    report = load_report(build(tmp_path / "r.zip", _spec()))

    assert report.entity == "00000001"
    assert report.label(ASSETS) == "자산"
    assert report.label(CURRENT) == CURRENT
    fact = report.facts[0]
    assert (fact.concept, fact.value, fact.precision) == (ASSETS, Decimal(3000000), Precision(-6))
    assert fact.context.period == Period(end=date(2025, 12, 31))
    assert report.facts[1].precision == Precision(None)
    relation = report.relations[0]
    assert relation.scope is Scope.CONSOLIDATED
    assert [item.concept for item in relation.items] == [CURRENT, NONCURRENT]


def test_location_points_at_the_source_line(tmp_path: Path) -> None:
    path = build(tmp_path / "r.zip", _spec())
    location = load_report(path).facts[1].location
    lines = members(_spec())[location.file].splitlines()
    assert CURRENT.replace("_", ":", 1) in lines[location.line - 1]


def test_reads_duration_nil_and_missing_decimals(tmp_path: Path) -> None:
    facts = [
        FactSpec("ifrs-full_Revenue", "5", None, period="2025-01-01~2025-12-31"),
        FactSpec(ASSETS, "", nil=True),
        FactSpec(CURRENT, "1", "이상함"),
    ]
    revenue, nil, odd = load_report(build(tmp_path / "r.zip", _spec(facts=facts))).facts
    assert revenue.context.period == Period(date(2025, 12, 31), date(2025, 1, 1))
    assert revenue.precision is None
    assert nil.value is None
    assert odd.precision is None


def test_skips_text_facts(tmp_path: Path) -> None:
    facts = [FactSpec("ifrs-full_DisclosureOfInventories", "본문", None, unit=None)]
    assert load_report(build(tmp_path / "r.zip", _spec(facts=facts))).facts == ()


def test_keeps_extra_dimensions(tmp_path: Path) -> None:
    typed = '<xbrldi:typedMember dimension="ifrs-full:SomeAxis"><v>가 나</v></xbrldi:typedMember>'
    facts = [FactSpec(ASSETS, "1", extra_dimension=typed)]
    (fact,) = load_report(build(tmp_path / "r.zip", _spec(facts=facts))).facts
    assert ("ifrs-full_SomeAxis", "가 나") in fact.context.dimensions


@pytest.mark.parametrize(
    ("name", "scope"),
    [
        ("[D210005] 재무상태표 - 별도 | Statement - Separate", Scope.SEPARATE),
        ("[D822430] 4. 범주별 금융상품 | 4. Financial instruments", None),
    ],
)
def test_scope_comes_from_role_name(tmp_path: Path, name: str, scope: Scope | None) -> None:
    report = load_report(build(tmp_path / "r.zip", _spec(roles={ROLE: name})))
    assert report.relations[0].scope is scope


def test_merges_links_with_the_same_role(tmp_path: Path) -> None:
    relations = [RelationSpec(ASSETS, {CURRENT: "1"}), RelationSpec(ASSETS, {NONCURRENT: "1"})]
    report = load_report(build(tmp_path / "r.zip", _spec(relations=relations)))
    assert len(report.relations) == 1
    assert len(report.relations[0].items) == 2


def test_stops_on_prohibited_arcs(tmp_path: Path) -> None:
    relations = [RelationSpec(ASSETS, {CURRENT: "1"}, arc_attributes='use="prohibited"')]
    with pytest.raises(XbrlFormatError, match="prohibited"):
        load_report(build(tmp_path / "r.zip", _spec(relations=relations)))


def test_rejects_unreadable_numbers(tmp_path: Path) -> None:
    for text in ("1,000", "NaN"):
        with pytest.raises(XbrlFormatError):
            load_report(build(tmp_path / "r.zip", _spec(facts=[FactSpec(ASSETS, text)])))


def test_rejects_missing_calculation_linkbase(tmp_path: Path) -> None:
    files = {k: v for k, v in members(_spec()).items() if not k.endswith("_cal.xml")}
    with pytest.raises(XbrlFormatError, match=r"_cal\.xml"):
        load_report(write_zip(tmp_path / "r.zip", files))


def test_does_not_expand_external_entities(tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("1234")
    files = members(_spec())
    name = next(n for n in files if n.endswith(".xbrl"))
    files[name] = f'<!DOCTYPE x [<!ENTITY e SYSTEM "{secret.as_uri()}">]>' + files[name].replace(
        ">3000000<", ">&e;<"
    )
    with pytest.raises(XbrlFormatError):
        load_report(write_zip(tmp_path / "r.zip", files))
