from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from tests.xbrl_builder import (
    NAMESPACES,
    ROOT,
    SEPARATE,
    FactSpec,
    NoteTableSpec,
    RelationSpec,
    ReportSpec,
    build,
)
from worker.normalize.schema import Normalized, Reason, Unmapped, normalize, total_assets
from worker.normalize.taxonomy import Taxonomy, load_taxonomies
from worker.parsing.xbrl import load_report
from worker.verifier.calculation import verify_calculations
from worker.verifier.finding import Verdict
from worker.verifier.rule import load_rules

DART = "http://dart.fss.or.kr/taxonomy/2019-10-01/ifrs/dart"
IFRS = "http://xbrl.ifrs.org/taxonomy/2010-04-30/ifrs"
DEPRECATED = "https://xbrl.ifrs.org/taxonomy/2023-03-23/ifrs-full"
OLD = Taxonomy.model_validate(
    {
        "version": "2019-10-01",
        "source": {"document": "시험", "clause": "시험", "url": "https://example.com"},
        "namespaces": {DART: "dart", IFRS: "ifrs-full", DEPRECATED: "ifrs-full"},
        "renamed": {"dart_OtherCurrentAssets": "ifrs-full_OtherCurrentAssets"},
        "not_in_reference": ["dart_Retired"],
        "definition_differs": ["ifrs-full_Changed"],
    }
)
OLD_NAMESPACES = {**NAMESPACES, "dart": DART, "ifrs-full": IFRS}


def _normalize(
    tmp_path: Path, spec: ReportSpec, taxonomies: tuple[Taxonomy, ...] = (OLD,)
) -> Normalized:
    return normalize(load_report(build(tmp_path / "r.zip", spec)), taxonomies)


def _names(result: Normalized) -> list[str]:
    return [fact.concept for fact in result.report.facts]


def test_reference_version_keeps_every_name(tmp_path: Path) -> None:
    spec = ReportSpec(
        facts=[FactSpec("ifrs-full_Assets", "3"), FactSpec("dart_BondsIssued", "1")],
        relations=[RelationSpec("ifrs-full_Assets", {"dart_BondsIssued": "1"})],
        labels={"ifrs-full_Assets": "자산"},
    )
    before = load_report(build(tmp_path / "r.zip", spec))
    result = normalize(before, load_taxonomies(ROOT))
    assert result.report == before
    assert result.version == "2024-06-30"
    assert result.unmapped == ()


def test_renames_facts_relations_labels_and_keeps_the_original_name(tmp_path: Path) -> None:
    spec = ReportSpec(
        facts=[FactSpec("dart_OtherCurrentAssets", "3")],
        relations=[RelationSpec("ifrs-full_Assets", {"dart_OtherCurrentAssets": "1"})],
        labels={"dart_OtherCurrentAssets": "기타유동자산"},
        namespaces=OLD_NAMESPACES,
    )
    report = _normalize(tmp_path, spec).report
    (fact,) = report.facts
    assert fact.concept == "ifrs-full_OtherCurrentAssets"
    assert fact.location.concept == "dart_OtherCurrentAssets"
    assert fact.value == Decimal(3)
    assert report.relations[0].items[0].concept == "ifrs-full_OtherCurrentAssets"
    assert report.label("ifrs-full_OtherCurrentAssets") == "기타유동자산"


def test_renames_dimensions_but_not_typed_values(tmp_path: Path) -> None:
    typed = '<xbrldi:typedMember dimension="ifrs:SomeAxis"><v>내부_등급</v></xbrldi:typedMember>'
    namespaces = {**OLD_NAMESPACES, "ifrs": IFRS}
    fact = FactSpec("ifrs_Assets", "1", member="ifrs:ConsolidatedMember", extra_dimension=typed)
    spec = ReportSpec(facts=[fact], relations=[], namespaces=namespaces)
    result = _normalize(tmp_path, spec)
    dimensions = result.report.facts[0].context.dimensions
    assert ("ifrs-full_SomeAxis", "내부_등급") in dimensions
    assert "ifrs-full_ConsolidatedMember" in {member for _, member in dimensions}
    assert result.unmapped == ()


def test_prefix_with_an_underscore(tmp_path: Path) -> None:
    # 2026-01-31 택사노미는 사용 중단된 IFRS 항목을 full_ifrs-depr 접두어로 쓴다.
    spec = ReportSpec(
        facts=[FactSpec("dart_X", "1")],
        relations=[],
        namespaces={**OLD_NAMESPACES, "full_ifrs-depr": DEPRECATED},
    )
    path = build(tmp_path / "r.zip", spec)
    report = load_report(path)
    old = report.facts[0]
    report = replace(report, facts=(replace(old, concept="full_ifrs-depr_Accruals"),))
    assert _names(normalize(report, (OLD,))) == ["ifrs-full_Accruals"]


@pytest.mark.parametrize(
    ("concept", "name", "reason"),
    [
        ("entity00000001_Custom", "entity00000001_Custom", Reason.EXTENSION),
        ("dart_Retired", f"{{{DART}}}Retired", Reason.NOT_IN_REFERENCE),
        ("ifrs-full_Changed", f"{{{IFRS}}}Changed", Reason.DEFINITION_DIFFERS),
    ],
)
def test_leaves_names_without_an_official_match_unmapped(
    tmp_path: Path, concept: str, name: str, reason: Reason
) -> None:
    spec = ReportSpec(facts=[FactSpec(concept, "1")], relations=[], namespaces=OLD_NAMESPACES)
    result = _normalize(tmp_path, spec)
    assert _names(result) == [name]
    assert result.report.facts[0].location.concept == concept
    assert result.unmapped == (Unmapped(concept, reason),)


def test_unregistered_version_never_passes_as_standard(tmp_path: Path) -> None:
    # K-IFRS 1118호처럼 아직 등록하지 않은 버전은 이름이 같아도 뜻이 같다고 보지 않는다.
    dart = "http://dart.fss.or.kr/taxonomy/2027-03-31/ifrs/dart"
    spec = ReportSpec(
        facts=[FactSpec("ifrs-full_Assets", "1")],
        relations=[],
        namespaces={**NAMESPACES, "dart": dart},
    )
    result = _normalize(tmp_path, spec, load_taxonomies(ROOT))
    assert result.version is None
    assert _names(result) == [f"{{{NAMESPACES['ifrs-full']}}}Assets"]
    assert Unmapped("ifrs-full_Assets", Reason.UNREGISTERED) in result.unmapped


def test_does_not_merge_an_old_item_with_its_successor(tmp_path: Path) -> None:
    spec = ReportSpec(
        facts=[
            FactSpec("dart_OtherCurrentAssets", "1"),
            FactSpec("ifrs-full_OtherCurrentAssets", "2"),
        ],
        relations=[],
        namespaces=OLD_NAMESPACES,
    )
    result = _normalize(tmp_path, spec)
    assert _names(result) == [f"{{{DART}}}OtherCurrentAssets", "ifrs-full_OtherCurrentAssets"]
    assert result.unmapped == (Unmapped("dart_OtherCurrentAssets", Reason.BOTH_REPORTED),)


def test_label_of_an_unmapped_name(tmp_path: Path) -> None:
    spec = ReportSpec(
        facts=[FactSpec("dart_Retired", "1")],
        relations=[],
        labels={"dart_Retired": "옛 항목"},
        namespaces=OLD_NAMESPACES,
    )
    report = _normalize(tmp_path, spec).report
    assert report.label(report.facts[0].concept) == "옛 항목"


def test_renamed_items_are_verified_like_the_originals(tmp_path: Path) -> None:
    spec = ReportSpec(
        facts=[
            FactSpec("ifrs-full_CurrentAssets", "3", "0"),
            FactSpec("dart_OtherCurrentAssets", "3", "0"),
        ],
        relations=[RelationSpec("ifrs-full_CurrentAssets", {"dart_OtherCurrentAssets": "1"})],
        namespaces=OLD_NAMESPACES,
    )
    rule = next(r for r in load_rules(ROOT) if r.id == "xbrl-calculation-linkbase")
    (finding,) = verify_calculations(_normalize(tmp_path, spec).report, rule)
    assert finding.verdict is Verdict.CONSISTENT
    assert finding.evidence[1].location.concept == "dart_OtherCurrentAssets"


DOCUMENT = {"DocumentTitle": [("ko", "사업보고서")]}


@pytest.mark.parametrize(
    ("facts", "expected"),
    [
        (
            [
                FactSpec("ifrs-full_Assets", "1", member=SEPARATE),
                FactSpec("ifrs-full_Assets", "2"),
                FactSpec("ifrs-full_Assets", "3", period="2024-12-31"),
            ],
            Decimal(2),
        ),
        ([FactSpec("ifrs-full_Assets", "1", member=SEPARATE)], Decimal(1)),
        ([FactSpec("ifrs-full_Assets", "3", period="2024-12-31")], None),
    ],
)
def test_total_assets_prefers_consolidated_at_period_end(
    tmp_path: Path, facts: list[FactSpec], expected: Decimal | None
) -> None:
    spec = ReportSpec(facts=facts, relations=[], document=DOCUMENT)
    found = total_assets(load_report(build(tmp_path / "r.zip", spec)))
    assert (found.value if found else None) == expected


def test_total_assets_needs_the_report_period(tmp_path: Path) -> None:
    spec = ReportSpec([FactSpec("ifrs-full_Assets", "1")], [], document={})
    assert total_assets(load_report(build(tmp_path / "r.zip", spec))) is None


def test_note_tables_use_the_same_names_as_facts(tmp_path: Path) -> None:
    old = "dart_OtherCurrentAssets"
    table = NoteTableSpec({old: ["dart_Part"]}, {"dart_Axis": {"dart_All": ["dart_Member"]}})
    spec = ReportSpec([FactSpec(old, "1")], [], namespaces=OLD_NAMESPACES, note_tables=[table])
    (found,) = _normalize(tmp_path, spec).report.note_tables
    assert found.items == {"ifrs-full_OtherCurrentAssets", "dart_Part"}
    assert found.children["ifrs-full_OtherCurrentAssets"] == ("dart_Part",)
    assert found.defaults == {"dart_Axis": "dart_All"}
