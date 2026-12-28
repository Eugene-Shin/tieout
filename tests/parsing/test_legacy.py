"""2022 사업연도까지의 공시: 기본 양식의 계산 관계에서 쓰지 않는 것만 빼서 적는다."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from tests.xbrl_builder import (
    NAMESPACES,
    FactSpec,
    RelationSpec,
    ReportSpec,
    legacy_members,
    write_zip,
)
from worker.normalize.taxonomy import load_taxonomies
from worker.parsing.base_taxonomy import VERSIONS, BaseTaxonomy, load_base, read_base, write_base
from worker.parsing.model import NoteTagging, Scope, XbrlReport
from worker.parsing.xbrl import XbrlFormatError, load_report

ROOT = Path(__file__).resolve().parents[2]
VERSION = "2019-10-01"
ROLE = f"http://dart.fss.or.kr/role/ifrs/dart_{VERSION}_role-D610000"
OTHER_ROLE = f"http://dart.fss.or.kr/role/ifrs/dart_{VERSION}_role-D610005"
CHANGES = "ifrs-full_ChangesInEquity"
OLD_NAMESPACES = {**NAMESPACES, "dart": f"http://dart.fss.or.kr/taxonomy/{VERSION}/ifrs/dart"}


def _base() -> BaseTaxonomy:
    base = load_base(VERSION)
    assert base is not None
    return base


def _prohibit(concept: str) -> RelationSpec:
    arc = next(a for a in _base().arcs[ROLE] if (a.total, a.concept) == (CHANGES, concept))
    return RelationSpec(
        CHANGES,
        {concept: str(arc.weight)},
        ROLE,
        'use="prohibited" priority="1"',
        str(arc.order),
    )


def _load(
    tmp_path: Path,
    relations: list[RelationSpec],
    presented: tuple[str, ...] = (ROLE,),
    namespaces: dict[str, str] = OLD_NAMESPACES,
) -> XbrlReport:
    spec = ReportSpec(
        facts=[FactSpec(CHANGES, "1")],
        relations=relations,
        labels={"entity00000001_A": "자체 항목"},
        namespaces=namespaces,
    )
    return load_report(write_zip(tmp_path / "r.zip", legacy_members(spec, presented)))


def _items(report: XbrlReport, total: str = CHANGES) -> set[str]:
    relation = next(r for r in report.relations if (r.role_uri, r.total) == (ROLE, total))
    return {item.concept for item in relation.items}


def test_keeps_official_relations_the_filing_does_not_prohibit(tmp_path: Path) -> None:
    official = {arc.concept for arc in _base().arcs[ROLE] if arc.total == CHANGES}
    removed = sorted(official)[0]
    assert _items(_load(tmp_path, [_prohibit(removed)])) == official - {removed}


def test_a_higher_priority_relation_wins_over_the_prohibition(tmp_path: Path) -> None:
    official = {arc.concept for arc in _base().arcs[ROLE] if arc.total == CHANGES}
    removed = sorted(official)[0]
    prohibition = _prohibit(removed)
    restored = RelationSpec(
        prohibition.total,
        prohibition.items,
        ROLE,
        'use="optional" priority="2"',
        prohibition.order,
    )
    assert _items(_load(tmp_path, [prohibition, restored])) == official


def test_adds_company_items(tmp_path: Path) -> None:
    added = RelationSpec(CHANGES, {"entity00000001_A": "1"}, ROLE)
    report = _load(tmp_path, [added])
    assert "entity00000001_A" in _items(report)
    assert report.label("entity00000001_A") == "자체 항목"


def test_reads_official_names_and_scopes(tmp_path: Path) -> None:
    report = _load(tmp_path, [], (ROLE, OTHER_ROLE))
    scopes = {relation.role_uri: relation.scope for relation in report.relations}
    assert scopes == {ROLE: Scope.CONSOLIDATED, OTHER_ROLE: Scope.SEPARATE}
    assert report.label(CHANGES) != CHANGES
    assert report.metadata.note_tagging is NoteTagging.ABSENT


def test_leaves_out_statements_the_company_does_not_present(tmp_path: Path) -> None:
    roles = {relation.role_uri for relation in _load(tmp_path, []).relations}
    assert roles == {ROLE}


def test_stops_when_the_official_relations_are_unknown(tmp_path: Path) -> None:
    dart = "http://dart.fss.or.kr/taxonomy/2010-04-30/ifrs/dart"
    with pytest.raises(XbrlFormatError, match="2010-04-30"):
        _load(tmp_path, [], namespaces={**NAMESPACES, "dart": dart})


def test_builds_the_official_relations_from_the_linkbases(tmp_path: Path) -> None:
    folder = tmp_path / "2019-10-01"
    (folder / "ifrs_for_dart").mkdir(parents=True)
    (folder / "labels").mkdir()
    ns = 'xmlns:link="http://www.xbrl.org/2003/linkbase" xmlns:xlink="http://www.w3.org/1999/xlink"'
    (folder / "ifrs_for_dart/rol_dart_2019-10-01.xsd").write_text(
        f'<s {ns}><link:roleType roleURI="{ROLE}"><link:definition>[D610000] Equity - Consolidated'
        " financial statements</link:definition></link:roleType></s>"
    )
    (folder / "ifrs_for_dart/cal_dart_2019-10-01_role-D610000.xml").write_text(
        f'<link:linkbase {ns}><link:calculationLink xlink:role="{ROLE}">'
        '<link:loc xlink:label="a" xlink:href="x.xsd#dart_A"/>'
        '<link:loc xlink:label="b" xlink:href="x.xsd#dart_B"/>'
        '<link:calculationArc xlink:arcrole="http://www.xbrl.org/2003/arcrole/summation-item"'
        ' xlink:from="a" xlink:to="b" order="1.5" weight="-1.0"/>'
        "</link:calculationLink></link:linkbase>"
    )
    (folder / "labels/lab_dart-ko_2019-10-01.xml").write_text(
        f'<link:linkbase {ns}><link:labelLink><link:loc xlink:label="a" xlink:href="x.xsd#dart_A"/>'
        '<link:label xlink:label="l" xlink:role="http://www.xbrl.org/2003/role/label">자산'
        '</link:label><link:labelArc xlink:from="a" xlink:to="l"/></link:labelLink></link:linkbase>'
    )
    base = read_base(folder)
    (arc,) = base.arcs[ROLE]
    assert (arc.total, arc.concept, arc.order, arc.weight) == (
        "dart_A",
        "dart_B",
        Decimal("1.5"),
        Decimal(-1),
    )
    assert base.labels == {"dart_A": "자산"}
    write_base(base, tmp_path / "out.json")
    assert "자산" in (tmp_path / "out.json").read_text(encoding="utf-8")
    assert json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))["version"] == VERSION
    assert BaseTaxonomy.load(tmp_path / "out.json") == base


def test_every_readable_version_has_a_mapping() -> None:
    """옛 공시는 접두어부터 달라서 표준 이름이 없으면 읽어도 검증하지 못한다."""
    mapped = {taxonomy.version for taxonomy in load_taxonomies(ROOT)}
    assert set(VERSIONS) <= mapped
    assert all(load_base(version) for version in VERSIONS)
