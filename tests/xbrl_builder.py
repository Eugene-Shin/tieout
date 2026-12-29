"""DART XBRL과 같은 모양의 작은 압축 파일을 만든다."""

import json
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
ROLE = "http://dart.fss.or.kr/role/ifrs/dart_2024-06-30_role-D210000"
CONSOLIDATED = "ifrs-full:ConsolidatedMember"
SEPARATE = "ifrs-full:SeparateMember"

_NS = (
    'xmlns:xbrli="http://www.xbrl.org/2003/instance" '
    'xmlns:link="http://www.xbrl.org/2003/linkbase" '
    'xmlns:xlink="http://www.w3.org/1999/xlink" '
    'xmlns:xbrldi="http://xbrl.org/2006/xbrldi" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
)
# DART 2024-06-30 택사노미로 작성한 보고서의 접두어와 이름공간.
NAMESPACES = {
    "ifrs-full": "http://xbrl.ifrs.org/taxonomy/2021-03-24/ifrs-full",
    "dart": "http://dart.fss.or.kr/taxonomy/2024-06-30/ifrs/dart",
    "dart-gcd": "http://dart.fss.or.kr/taxonomy/2024-06-30/ifrs/dart-gcd",
    "entity00000001": "http://dart.fss.or.kr/taxonomy/2025-12-31/entity00000001",
}
_SUMMATION = "http://www.xbrl.org/2003/arcrole/summation-item"


@dataclass(frozen=True)
class FactSpec:
    concept: str
    value: str
    decimals: str | None = "-6"
    member: str = CONSOLIDATED
    period: str = "2025-12-31"
    component: str = ""
    extra_dimension: str = ""
    nil: bool = False
    unit: str | None = "KRW"


@dataclass(frozen=True)
class RelationSpec:
    total: str
    items: Mapping[str, str]
    role: str = ROLE
    arc_attributes: str = ""
    # 비어 있으면 적은 순서대로 1부터 붙인다.
    order: str = ""


@dataclass(frozen=True)
class NoteTableSpec:
    """상세 태깅된 주석 표 하나. 정의 링크베이스에 줄 항목과 축의 계층으로 실린다."""

    # 줄 항목과 그 아래 항목. 아래 항목이 없으면 비워 둔다.
    items: Mapping[str, Sequence[str]]
    # 축 → 구성요소와 그 아래 구성요소. 첫 구성요소가 축의 기본값(합계)이다.
    axes: Mapping[str, Mapping[str, Sequence[str]]] = field(default_factory=dict)
    role: str = "http://dart.fss.or.kr/role/ifrs/ias_16_role-D822105a"
    name: str = "[D822105a] 유형자산의 공시 | Disclosure"


@dataclass
class ReportSpec:
    facts: Sequence[FactSpec]
    relations: Sequence[RelationSpec]
    roles: Mapping[str, str] = field(
        default_factory=lambda: {ROLE: "[D210000] 재무상태표 - 연결 | Statement - Consolidated"}
    )
    labels: Mapping[str, str] = field(default_factory=dict)
    namespaces: Mapping[str, str] = field(default_factory=lambda: NAMESPACES)
    # 문서 정보(dart-gcd): 항목 이름 → (언어, 값) 목록. document_period는 보고서의 대상 기간.
    document: Mapping[str, Sequence[tuple[str, str]]] = field(
        default_factory=lambda: {"DocumentTitle": [("ko", "사업보고서")]}
    )
    document_period: str = "2025-01-01~2025-12-31"
    note_tables: Sequence[NoteTableSpec] = ()
    # 표시 링크베이스: (역할, 항목, 레이블 종류) 목록. 비어 있으면 파일을 만들지 않는다.
    presented: Sequence[tuple[str, str, str]] = ()


def _loc(concept: str) -> str:
    return (
        f'<link:loc xlink:type="locator" xlink:label="{concept}" xlink:href="core.xsd#{concept}"/>'
    )


def _context(index: int, fact: FactSpec) -> str:
    axis = "ifrs-full:ConsolidatedAndSeparateFinancialStatementsAxis"
    start, _, end = fact.period.rpartition("~")
    period = (
        f"<xbrli:startDate>{start}</xbrli:startDate><xbrli:endDate>{end}</xbrli:endDate>"
        if start
        else f"<xbrli:instant>{end}</xbrli:instant>"
    )
    component = (
        '<xbrldi:explicitMember dimension="ifrs-full:ComponentsOfEquityAxis">'
        f"{fact.component.replace('_', ':', 1)}</xbrldi:explicitMember>"
        if fact.component
        else ""
    )
    return (
        f'<xbrli:context id="c{index}"><xbrli:entity>'
        '<xbrli:identifier scheme="http://dart.fss.or.kr/ifrs/CIK">00000001</xbrli:identifier>'
        f'<xbrli:segment><xbrldi:explicitMember dimension="{axis}">{fact.member}'
        f"</xbrldi:explicitMember>{component}{fact.extra_dimension}</xbrli:segment></xbrli:entity>"
        f"<xbrli:period>{period}</xbrli:period></xbrli:context>"
    )


def _fact(index: int, fact: FactSpec) -> str:
    name = fact.concept.replace("_", ":", 1)
    attributes = f'contextRef="c{index}"'
    if fact.unit is not None:
        attributes += f' unitRef="{fact.unit}"'
    if fact.decimals is not None:
        attributes += f' decimals="{fact.decimals}"'
    if fact.nil:
        return f'<{name} {attributes} xsi:nil="true"/>'
    return f"<{name} {attributes}>{fact.value}</{name}>"


def _document(spec: ReportSpec) -> str:
    if not spec.document or "dart-gcd" not in spec.namespaces:
        return ""
    start, _, end = spec.document_period.rpartition("~")
    context = (
        '<xbrli:context id="doc"><xbrli:entity>'
        '<xbrli:identifier scheme="http://dart.fss.or.kr/ifrs/CIK">00000001</xbrli:identifier>'
        f"</xbrli:entity><xbrli:period><xbrli:startDate>{start}</xbrli:startDate>"
        f"<xbrli:endDate>{end}</xbrli:endDate></xbrli:period></xbrli:context>"
    )
    return context + "".join(
        f'<dart-gcd:{name} contextRef="doc" xml:lang="{language}">{text}</dart-gcd:{name}>'
        for name, texts in spec.document.items()
        for language, text in texts
    )


_DIMENSIONS = "http://xbrl.org/int/dim/arcrole"


def _definition_link(table: NoteTableSpec) -> str:
    arcs = [("all", "Items", "Table")]
    for axis, tree in table.axes.items():
        default = next(iter(tree))
        arcs += [
            ("hypercube-dimension", "Table", axis),
            ("dimension-default", axis, default),
            ("dimension-domain", axis, default),
        ]
        arcs += [("domain-member", a, b) for a, children in tree.items() for b in children]
    for item, children in table.items.items():
        arcs += [("domain-member", "Items", item)]
        arcs += [("domain-member", item, child) for child in children]
    return (
        f'<link:definitionLink xlink:type="extended" xlink:role="{table.role}">'
        + "".join(_loc(name) for name in dict.fromkeys(n for _, a, b in arcs for n in (a, b)))
        + "".join(
            f'<link:definitionArc xlink:type="arc" xlink:arcrole="{_DIMENSIONS}/{kind}" '
            f'xlink:from="{a}" xlink:to="{b}" order="{order}"/>'
            for order, (kind, a, b) in enumerate(arcs, 1)
        )
        + "</link:definitionLink>"
    )


def members(spec: ReportSpec) -> dict[str, str]:
    """압축 파일에 들어갈 파일 이름과 내용."""
    body = "\n".join(
        [_context(i, f) for i, f in enumerate(spec.facts)]
        + [_fact(i, f) for i, f in enumerate(spec.facts)]
        + [_document(spec)]
    )
    ns = " ".join([_NS, *(f'xmlns:{prefix}="{uri}"' for prefix, uri in spec.namespaces.items())])
    roles = "".join(
        f'<link:roleType id="r{i}" roleURI="{uri}"><link:definition>{name}</link:definition>'
        "</link:roleType>"
        for i, (uri, name) in enumerate(
            {**spec.roles, **{table.role: table.name for table in spec.note_tables}}.items()
        )
    )
    links = "".join(
        f'<link:calculationLink xlink:type="extended" xlink:role="{relation.role}">'
        + "".join(_loc(c) for c in (relation.total, *relation.items))
        + "".join(
            f'<link:calculationArc xlink:type="arc" xlink:arcrole="{_SUMMATION}" '
            f'xlink:from="{relation.total}" xlink:to="{concept}" weight="{weight}" '
            f'order="{relation.order or order}" '
            f"{relation.arc_attributes}/>"
            for order, (concept, weight) in enumerate(relation.items.items(), 1)
        )
        + "</link:calculationLink>"
        for relation in spec.relations
    )
    labels = "".join(
        f'{_loc(concept)}<link:label xlink:type="resource" xlink:label="l_{concept}" '
        f'xlink:role="http://www.xbrl.org/2003/role/label" xml:lang="ko">{text}</link:label>'
        f'<link:labelArc xlink:type="arc" xlink:from="{concept}" xlink:to="l_{concept}"/>'
        for concept, text in spec.labels.items()
    )
    stem = "entity00000001_2025-12-31"
    files = {
        f"{stem}.xbrl": f"<xbrli:xbrl {ns}>\n{body}\n</xbrli:xbrl>",
        f"{stem}.xsd": f"<schema {ns}>{roles}</schema>",
        f"{stem}_cal.xml": f"<link:linkbase {ns}>{links}</link:linkbase>",
        f"{stem}_lab-ko.xml": (
            f"<link:linkbase {ns}><link:labelLink>{labels}</link:labelLink></link:linkbase>"
        ),
    }
    if spec.note_tables:
        links = "".join(map(_definition_link, spec.note_tables))
        files[f"{stem}_def.xml"] = f"<link:linkbase {ns}>{links}</link:linkbase>"
    if spec.presented:
        links = "".join(
            f'<link:presentationLink xlink:type="extended" xlink:role="{role}">'
            f'{_loc("Items")}{_loc(concept)}<link:presentationArc xlink:type="arc" '
            f'xlink:from="Items" xlink:to="{concept}" '
            f'preferredLabel="http://www.xbrl.org/2009/role/{label}"/></link:presentationLink>'
            for role, concept, label in spec.presented
        )
        files[f"{stem}_pre.xml"] = f"<link:linkbase {ns}>{links}</link:linkbase>"
    return files


def legacy_members(spec: ReportSpec, presented: Sequence[str] = ()) -> dict[str, str]:
    """2022 사업연도까지의 구조. 하위 폴더로 나뉘고 폴더 구분자가 역슬래시다."""
    files = members(spec)
    by_suffix = {name.rpartition("2025-12-31")[2]: text for name, text in files.items()}
    folder = "ifrs_for_00000001\\dimensions_ifrs_for_00000001\\"
    roles = "".join(f'<link:presentationLink xlink:role="{role}"/>' for role in presented)
    return {
        "00000001_2013-04-30.xbrl": by_suffix[".xbrl"],
        "00000001_entry_point_2013-04-30.xsd": "<schema/>",
        f"{folder}cal_ifrs_for_00000001_2013-04-30.xml": by_suffix["_cal.xml"],
        f"{folder}pre_ifrs_for_00000001_2013-04-30.xml": (
            f"<link:linkbase {_NS}>{roles}</link:linkbase>"
        ),
        f"{folder}role_ifrs_for_00000001-dim_2013-04-30.xsd": "<schema/>",
        "labels\\lab_00000001-ko_2013-04-30.xml": by_suffix["_lab-ko.xml"],
        "labels\\lab_00000001-en_2013-04-30.xml": f"<link:linkbase {_NS}/>",
    }


def write_zip(path: Path, files: Mapping[str, str]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return path


def build(path: Path, spec: ReportSpec) -> Path:
    return write_zip(path, members(spec))


def load_case(relative: str) -> tuple[ReportSpec, dict[str, str]]:
    """규칙 테스트 사례(JSON)를 보고서와 기대 판정으로 바꾼다."""
    case: dict[str, Any] = json.loads((ROOT / relative).read_text(encoding="utf-8"))
    decimals = str(case["decimals"])
    facts = case["facts"]
    spec = ReportSpec(
        # 기간이나 자본 구성요소가 필요한 사례는 목록으로, 나머지는 {항목: 값}으로 적는다.
        facts=[FactSpec(**fact, decimals=decimals) for fact in facts]
        if isinstance(facts, list)
        else [FactSpec(c, str(v), decimals) for c, v in facts.items()],
        relations=[
            RelationSpec(r["total"], {c: str(w) for c, w in r["items"].items()})
            for r in case["relations"]
        ],
    )
    return spec, case["expected"]
