"""OpenDART XBRL 압축 파일을 읽어 사실값과 계산 관계로 바꾼다.

개념 ID는 `접두어_이름`(예: ifrs-full_Assets)으로 통일한다. 링크베이스 loc의 href 조각이
이 형태이고, 인스턴스의 요소 이름은 네임스페이스 접두어로 같은 형태를 만든다.
"""

import re
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from lxml import etree

from worker.parsing.base_taxonomy import BaseTaxonomy, load_base
from worker.parsing.body import Statement
from worker.parsing.linkbase import (
    LINK,
    XLINK,
    Arc,
    DisplaySigns,
    XbrlFormatError,
    read_arcs,
    read_display_signs,
    read_labels,
    read_role_names,
    read_tables,
    required,
    resolve_arcs,
)
from worker.parsing.model import (
    CalculationItem,
    CalculationRelation,
    Context,
    Fact,
    NoteTagging,
    Period,
    Precision,
    ReportMetadata,
    Scope,
    SourceLocation,
    TaggedTable,
    XbrlReport,
)

__all__ = ["XbrlFormatError", "load_report"]

XBRLI = "http://www.xbrl.org/2003/instance"
XBRLDI = "http://xbrl.org/2006/xbrldi"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
XSI_NIL = "{http://www.w3.org/2001/XMLSchema-instance}nil"


# 압축 폭탄 방지. 삼성전자 2025 사업보고서의 가장 큰 파일이 약 4.4MB다.
MAX_MEMBER_BYTES = 200 * 1024 * 1024

# 주석 표의 역할 번호. 끝자리가 연결은 0, 별도는 5다. U는 공식 번호가 없어 회사가 만든 주석이다.
_NOTE_ROLE = re.compile(r"\[[DU]8\d*([05])[a-z]*\]")
_NOTE_SCOPES = {"0": Scope.CONSOLIDATED, "5": Scope.SEPARATE}
# 재무제표의 역할 번호. 회사가 따로 만든 표는 D 대신 U나 DX 등으로 시작한다.
_STATEMENT_ROLE = re.compile(r"\[[A-Z]+([2-6])\d+[a-z]*\]")
_ROLE_STATEMENTS = {
    "2": Statement.FINANCIAL_POSITION,
    "3": Statement.PROFIT_OR_LOSS,
    "4": Statement.PROFIT_OR_LOSS,
    "5": Statement.CASH_FLOWS,
    "6": Statement.CHANGES_IN_EQUITY,
}


@dataclass(frozen=True, slots=True)
class _Definitions:
    """인스턴스 밖에서 읽는 것: 계산 관계, 역할 이름, 레이블, 주석 표, 부호 표시."""

    arcs: list[Arc]
    role_names: dict[str, str]
    labels: dict[str, str]
    note_tables: list[TaggedTable] = field(default_factory=list)
    display_signs: DisplaySigns = field(default_factory=dict)


def load_report(path: Path) -> XbrlReport:
    """OpenDART `fnlttXbrl`로 받은 압축 파일 하나를 읽는다."""
    with zipfile.ZipFile(path) as archive:
        instance_name = _find_one(archive, ".xbrl")
        instance = _parse(archive, instance_name)
        legacy = _find_by_prefix(archive, "cal_ifrs_for_")
        definitions = (
            _read_definitions(archive)
            if legacy is None
            else _read_legacy_definitions(archive, legacy, _base_of(instance))
        )

    contexts = _read_contexts(instance)
    return XbrlReport(
        entity=_single_entity(contexts),
        instance_file=instance_name,
        facts=tuple(_read_facts(instance, contexts, instance_name)),
        relations=tuple(_to_relations(definitions.arcs, definitions.role_names)),
        labels=definitions.labels,
        namespaces={prefix: uri for prefix, uri in instance.nsmap.items() if prefix},
        metadata=_read_metadata(instance, contexts, definitions.role_names),
        note_tables=tuple(definitions.note_tables),
        display_signs=definitions.display_signs,
    )


def _read_definitions(archive: zipfile.ZipFile) -> _Definitions:
    schema = _parse(archive, _find_one(archive, ".xsd"))
    arcs = read_arcs(_parse(archive, _find_one(archive, "_cal.xml")))
    if any(arc.prohibited for arc in arcs):
        # 금지 관계는 기본 택사노미와 함께 풀어야 한다. 조용히 틀리지 않게 멈춘다.
        raise XbrlFormatError("prohibited 계산 관계는 아직 지원하지 않는다")
    label_name = _find_optional(archive, "_lab-ko.xml")
    table_name = _find_optional(archive, "_def.xml")
    role_names = read_role_names(schema)
    notes = {
        uri: (_NOTE_SCOPES[match[1]], name)
        for uri, name in role_names.items()
        if (match := _NOTE_ROLE.match(name))
    }
    return _Definitions(
        arcs=arcs,
        role_names=role_names,
        labels=read_labels(_parse(archive, label_name)) if label_name else {},
        note_tables=read_tables(_parse(archive, table_name), notes) if table_name else [],
        display_signs=_read_display_signs(archive, role_names),
    )


def _read_display_signs(archive: zipfile.ZipFile, role_names: dict[str, str]) -> DisplaySigns:
    statements: dict[str, tuple[Scope, str]] = {
        uri: (scope, _ROLE_STATEMENTS[match[1]])
        for uri, name in role_names.items()
        if (match := _STATEMENT_ROLE.match(name)) and (scope := _scope_of(name))
    }
    try:
        name = _find_optional(archive, "_pre.xml")
        return read_display_signs(_parse(archive, name), statements) if name else {}
    except XbrlFormatError:
        # 본문에 부호 표시가 있으면 쓰지 않는 파일이라 읽지 못해도 나머지는 검증한다.
        return {}


def _read_legacy_definitions(
    archive: zipfile.ZipFile, calculation: str, base: BaseTaxonomy
) -> _Definitions:
    """2022 사업연도까지의 공시. 기본 양식에서 바꾼 것만 적으므로 공식 자료와 합쳐 읽는다."""
    changes = read_arcs(_parse(archive, calculation))
    presentation = _find_by_prefix(archive, "pre_ifrs_for_")
    label_name = _find_by_prefix(archive, "lab_", "-ko")
    roles = {arc.role_uri for arc in changes}
    if presentation is not None:
        # 기본 양식을 그대로 쓴 표는 계산 링크베이스에 나오지 않는다.
        links = _parse(archive, presentation).iterfind(f"{{{LINK}}}presentationLink")
        roles |= {required(link, f"{{{XLINK}}}role") for link in links}
    official = [arc for role in sorted(roles) for arc in base.arcs.get(role, ())]
    company_labels = read_labels(_parse(archive, label_name)) if label_name else {}
    return _Definitions(
        arcs=resolve_arcs([*official, *changes]),
        role_names={role: name for role, name in base.role_names.items() if role in roles},
        labels=base.labels | company_labels,
    )


def _base_of(instance: etree._Element) -> BaseTaxonomy:
    namespace = instance.nsmap.get("dart") or ""
    match = re.fullmatch(r"http://dart\.fss\.or\.kr/taxonomy/([\d-]+)/ifrs/dart", namespace)
    base = load_base(match[1]) if match else None
    if base is None:
        version = match[1] if match else namespace or "알 수 없는"
        raise XbrlFormatError(f"{version} 택사노미의 공식 계산 관계가 없어 읽을 수 없다")
    return base


def _find_by_prefix(archive: zipfile.ZipFile, prefix: str, part: str = "") -> str | None:
    """하위 폴더까지 찾는다. 옛 공시의 압축 파일은 폴더 구분자가 역슬래시다."""
    names = {name: re.split(r"[\\/]", name)[-1] for name in archive.namelist()}
    found = [name for name, base in names.items() if base.startswith(prefix) and part in base]
    if len(found) > 1:
        raise XbrlFormatError(f"{prefix} 파일이 여러 개다: {found}")
    return found[0] if found else None


def _find_optional(archive: zipfile.ZipFile, suffix: str) -> str | None:
    names = [n for n in archive.namelist() if n.lower().endswith(suffix)]
    if len(names) > 1:
        raise XbrlFormatError(f"{suffix} 파일이 여러 개다: {names}")
    return names[0] if names else None


def _find_one(archive: zipfile.ZipFile, suffix: str) -> str:
    name = _find_optional(archive, suffix)
    if name is None:
        raise XbrlFormatError(f"{suffix} 파일이 없다")
    return name


def _parse(archive: zipfile.ZipFile, name: str) -> etree._Element:
    if archive.getinfo(name).file_size > MAX_MEMBER_BYTES:
        raise XbrlFormatError(f"{name} 파일이 너무 크다")
    content = archive.read(name)
    parser = _parser()
    try:
        return etree.fromstring(content, parser)
    except etree.XMLSyntaxError as error:
        if {entry.type for entry in parser.error_log} == {etree.ErrorTypes.WAR_NS_URI}:
            # 이름공간에 URI가 아닌 글자(예: "자체작성")를 적은 공시가 있다. XML 문법은 맞고
            # 다른 오류도 없으므로 그대로 읽는다. 다른 오류가 하나라도 있으면 읽지 않는다.
            return etree.fromstring(content, _parser(recover=True))
        raise XbrlFormatError(f"{name} 파일을 XML로 읽을 수 없다: {error}") from error


def _parser(*, recover: bool = False) -> etree.XMLParser:
    return etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        remove_comments=True,
        recover=recover,
    )


def _text(element: etree._Element, path: str) -> str:
    found = element.find(path)
    text = (found.text or "").strip() if found is not None else ""
    if not text:
        raise XbrlFormatError(f"{element.tag} 요소에 {path} 값이 없다")
    return text


def _concept_id(qname: str) -> str:
    return qname.strip().replace(":", "_", 1)


def _read_contexts(instance: etree._Element) -> dict[str, Context]:
    contexts: dict[str, Context] = {}
    for element in instance.iterfind(f"{{{XBRLI}}}context"):
        context_id = required(element, "id")
        contexts[context_id] = Context(
            id=context_id,
            entity=_text(element, f".//{{{XBRLI}}}identifier"),
            period=_read_period(element),
            dimensions=frozenset(_read_dimensions(element)),
        )
    return contexts


def _read_period(context: etree._Element) -> Period:
    if context.find(f".//{{{XBRLI}}}instant") is not None:
        return Period(end=_date(_text(context, f".//{{{XBRLI}}}instant")))
    return Period(
        start=_date(_text(context, f".//{{{XBRLI}}}startDate")),
        end=_date(_text(context, f".//{{{XBRLI}}}endDate")),
    )


def _date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as error:
        raise XbrlFormatError(f"날짜를 읽을 수 없다: {text}") from error


def _read_dimensions(context: etree._Element) -> list[tuple[str, str]]:
    dimensions = [
        (_concept_id(required(member, "dimension")), _concept_id(member.text or ""))
        for member in context.iter(f"{{{XBRLDI}}}explicitMember")
    ]
    for member in context.iter(f"{{{XBRLDI}}}typedMember"):
        text = " ".join("".join(str(t) for t in member.itertext()).split())
        dimensions.append((_concept_id(required(member, "dimension")), text))
    return dimensions


def _single_entity(contexts: dict[str, Context]) -> str:
    entities = {context.entity for context in contexts.values()}
    if len(entities) != 1:
        raise XbrlFormatError(f"보고 회사가 하나가 아니다: {sorted(entities)}")
    return entities.pop()


def _read_facts(instance: etree._Element, contexts: dict[str, Context], file: str) -> list[Fact]:
    """숫자 사실값만 읽는다. unitRef가 없는 문자 사실값(블록 태깅 주석 등)은 대상이 아니다."""
    facts: list[Fact] = []
    for element in instance:
        unit, context_id = element.get("unitRef"), element.get("contextRef")
        if unit is None or context_id is None:
            continue
        if context_id not in contexts:
            raise XbrlFormatError(f"정의되지 않은 컨텍스트다: {context_id}")
        name = etree.QName(element)
        if instance.nsmap.get(element.prefix) != name.namespace:
            # 같은 접두어가 다른 택사노미를 가리키면 항목 이름만으로 구분할 수 없다.
            raise XbrlFormatError(f"{element.prefix} 접두어의 이름공간이 문서 안에서 바뀐다")
        concept = f"{element.prefix}_{name.localname}"
        facts.append(
            Fact(
                concept=concept,
                context=contexts[context_id],
                unit=unit,
                value=_read_value(element),
                precision=_read_precision(element.get("decimals")),
                location=SourceLocation(file, _line(element), context_id, concept),
            )
        )
    return facts


def _read_metadata(
    instance: etree._Element, contexts: dict[str, Context], role_names: dict[str, str]
) -> ReportMetadata:
    title = _document_item(instance, "DocumentTitle")
    market = _document_item(instance, "DomesticExchange")
    context = contexts.get(title.get("contextRef", "")) if title is not None else None
    has_notes = any(name.startswith("[D8") for name in role_names.values())
    return ReportMetadata(
        report_type=_element_text(title),
        market=_element_text(market),
        period=context.period if context is not None else None,
        note_tagging=NoteTagging.DETAILED if has_notes else NoteTagging.ABSENT,
    )


def _document_item(instance: etree._Element, name: str) -> etree._Element | None:
    """문서 정보(dart-gcd) 항목의 한국어 값. 같은 항목이 영어로도 실린다."""
    namespace = instance.nsmap.get("dart-gcd")
    found = instance.iterfind(f"{{{namespace}}}{name}")
    return next((element for element in found if element.get(XML_LANG) == "ko"), None)


def _element_text(element: etree._Element | None) -> str | None:
    return (element.text or "").strip() or None if element is not None else None


def _line(element: etree._Element) -> int:
    # lxml-stubs는 sourceline을 잘못 선언해 두어 실제 값으로 좁힌다.
    line: object = element.sourceline
    return line if isinstance(line, int) else 0


def _read_value(element: etree._Element) -> Decimal | None:
    if element.get(XSI_NIL) in {"true", "1"}:
        return None
    text = (element.text or "").strip()
    try:
        value = Decimal(text)
    except InvalidOperation as error:
        raise XbrlFormatError(f"{element.sourceline}행의 숫자를 읽을 수 없다: {text!r}") from error
    if not value.is_finite():
        raise XbrlFormatError(f"{element.sourceline}행의 숫자가 유한하지 않다: {text!r}")
    return value


def _read_precision(decimals: str | None) -> Precision | None:
    if decimals == "INF":
        return Precision(None)
    try:
        return Precision(int(decimals)) if decimals is not None else None
    except ValueError:
        return None


def _scope_of(role_name: str) -> Scope | None:
    """역할 이름의 한글 부분 끝에 붙은 '- 연결', '- 별도'를 읽는다. 옛 공식 이름은 영어뿐이다."""
    match = re.search(
        r"-\s*(연결|별도|Consolidated financial statements|Separate financial statements)\s*$",
        role_name.split("|")[0],
    )
    if match is None:
        return None
    return Scope.CONSOLIDATED if match[1].startswith(("연결", "Consolidated")) else Scope.SEPARATE


def _to_relations(arcs: list[Arc], role_names: dict[str, str]) -> list[CalculationRelation]:
    # 같은 역할이 여러 calculationLink로 나뉘어 있어도 하나의 관계망이다.
    arcs_by_role: dict[str, list[Arc]] = defaultdict(list)
    for arc in arcs:
        arcs_by_role[arc.role_uri].append(arc)
    relations: list[CalculationRelation] = []
    for role_uri, role_arcs in arcs_by_role.items():
        items_by_total: dict[str, list[CalculationItem]] = defaultdict(list)
        for arc in sorted(role_arcs, key=lambda arc: arc.order):
            item = CalculationItem(arc.concept, arc.weight)
            if item not in items_by_total[arc.total]:
                items_by_total[arc.total].append(item)
        role_name = role_names.get(role_uri, role_uri)
        relations.extend(
            CalculationRelation(role_uri, role_name, _scope_of(role_name), total, tuple(items))
            for total, items in items_by_total.items()
        )
    return relations
