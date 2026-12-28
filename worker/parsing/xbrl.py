"""OpenDART XBRL 압축 파일을 읽어 사실값과 계산 관계로 바꾼다.

개념 ID는 `접두어_이름`(예: ifrs-full_Assets)으로 통일한다. 링크베이스 loc의 href 조각이
이 형태이고, 인스턴스의 요소 이름은 네임스페이스 접두어로 같은 형태를 만든다.
"""

import re
import zipfile
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from lxml import etree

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
    XbrlReport,
)

XBRLI = "http://www.xbrl.org/2003/instance"
LINK = "http://www.xbrl.org/2003/linkbase"
XLINK = "http://www.w3.org/1999/xlink"
XBRLDI = "http://xbrl.org/2006/xbrldi"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
XSI_NIL = "{http://www.w3.org/2001/XMLSchema-instance}nil"

SUMMATION_ARCROLES = frozenset(
    {
        "http://www.xbrl.org/2003/arcrole/summation-item",
        "https://xbrl.org/2023/arcrole/summation-item",
    }
)
STANDARD_LABEL = "http://www.xbrl.org/2003/role/label"

# 압축 폭탄 방지. 삼성전자 2025 사업보고서의 가장 큰 파일이 약 4.4MB다.
MAX_MEMBER_BYTES = 200 * 1024 * 1024


class XbrlFormatError(ValueError):
    """XBRL 압축 파일의 구조가 예상과 다르다."""


def load_report(path: Path) -> XbrlReport:
    """OpenDART `fnlttXbrl`로 받은 압축 파일 하나를 읽는다."""
    with zipfile.ZipFile(path) as archive:
        instance_name = _find_one(archive, ".xbrl")
        instance = _parse(archive, instance_name)
        schema = _parse(archive, _find_one(archive, ".xsd"))
        calculation = _parse(archive, _find_one(archive, "_cal.xml"))
        label_name = _find_optional(archive, "_lab-ko.xml")
        labels = _read_labels(_parse(archive, label_name)) if label_name else {}

    contexts = _read_contexts(instance)
    role_names = _read_role_names(schema)
    return XbrlReport(
        entity=_single_entity(contexts),
        instance_file=instance_name,
        facts=tuple(_read_facts(instance, contexts, instance_name)),
        relations=tuple(_read_relations(calculation, role_names)),
        labels=labels,
        namespaces={prefix: uri for prefix, uri in instance.nsmap.items() if prefix},
        metadata=_read_metadata(instance, contexts, role_names),
    )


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
    parser = etree.XMLParser(
        resolve_entities=False, no_network=True, load_dtd=False, remove_comments=True
    )
    try:
        return etree.fromstring(archive.read(name), parser)
    except etree.XMLSyntaxError as error:
        raise XbrlFormatError(f"{name} 파일을 XML로 읽을 수 없다: {error}") from error


def _required(element: etree._Element, attribute: str) -> str:
    value = element.get(attribute)
    if value is None:
        raise XbrlFormatError(f"{element.tag} 요소에 {attribute} 속성이 없다")
    return value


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
        context_id = _required(element, "id")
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
        (_concept_id(_required(member, "dimension")), _concept_id(member.text or ""))
        for member in context.iter(f"{{{XBRLDI}}}explicitMember")
    ]
    for member in context.iter(f"{{{XBRLDI}}}typedMember"):
        text = " ".join("".join(str(t) for t in member.itertext()).split())
        dimensions.append((_concept_id(_required(member, "dimension")), text))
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


def _read_role_names(schema: etree._Element) -> dict[str, str]:
    return {
        _required(role, "roleURI"): (role.findtext(f"{{{LINK}}}definition") or "").strip()
        for role in schema.iter(f"{{{LINK}}}roleType")
    }


def _scope_of(role_name: str) -> Scope | None:
    """역할 이름의 한글 부분 끝에 붙은 '- 연결', '- 별도'를 읽는다."""
    match = re.search(r"-\s*(연결|별도)\s*$", role_name.split("|")[0])
    return Scope(match.group(1)) if match else None


def _locators(link: etree._Element) -> dict[str, str]:
    return {
        _required(loc, f"{{{XLINK}}}label"): _required(loc, f"{{{XLINK}}}href").rpartition("#")[2]
        for loc in link.iterfind(f"{{{LINK}}}loc")
    }


def _read_relations(
    linkbase: etree._Element, role_names: dict[str, str]
) -> list[CalculationRelation]:
    # 같은 역할이 여러 calculationLink로 나뉘어 있어도 하나의 관계망이다.
    arcs_by_role: dict[str, list[tuple[str, CalculationItem, Decimal]]] = defaultdict(list)
    for link in linkbase.iterfind(f"{{{LINK}}}calculationLink"):
        role_uri = _required(link, f"{{{XLINK}}}role")
        locators = _locators(link)
        for arc in link.iterfind(f"{{{LINK}}}calculationArc"):
            if arc.get(f"{{{XLINK}}}arcrole") not in SUMMATION_ARCROLES:
                continue
            if arc.get("use") == "prohibited":
                # 금지 관계는 기본 택사노미와 함께 풀어야 한다. 조용히 틀리지 않게 멈춘다.
                raise XbrlFormatError("prohibited 계산 관계는 아직 지원하지 않는다")
            try:
                total = locators[_required(arc, f"{{{XLINK}}}from")]
                concept = locators[_required(arc, f"{{{XLINK}}}to")]
                weight = Decimal(_required(arc, "weight"))
                order = Decimal(arc.get("order", "1"))
            except (KeyError, InvalidOperation) as error:
                raise XbrlFormatError(f"{arc.sourceline}행의 계산 관계를 읽을 수 없다") from error
            arcs_by_role[role_uri].append((total, CalculationItem(concept, weight), order))

    relations: list[CalculationRelation] = []
    for role_uri, arcs in arcs_by_role.items():
        items_by_total: dict[str, list[CalculationItem]] = defaultdict(list)
        for total, item, _ in sorted(arcs, key=lambda arc: arc[2]):
            if item not in items_by_total[total]:
                items_by_total[total].append(item)
        role_name = role_names.get(role_uri, role_uri)
        relations.extend(
            CalculationRelation(role_uri, role_name, _scope_of(role_name), total, tuple(items))
            for total, items in items_by_total.items()
        )
    return relations


def _read_labels(linkbase: etree._Element) -> dict[str, str]:
    labels: dict[str, str] = {}
    for link in linkbase.iterfind(f"{{{LINK}}}labelLink"):
        locators = _locators(link)
        texts = {
            _required(label, f"{{{XLINK}}}label"): " ".join((label.text or "").split())
            for label in link.iterfind(f"{{{LINK}}}label")
            if label.get(f"{{{XLINK}}}role") == STANDARD_LABEL
        }
        for arc in link.iterfind(f"{{{LINK}}}labelArc"):
            concept = locators.get(_required(arc, f"{{{XLINK}}}from"))
            text = texts.get(_required(arc, f"{{{XLINK}}}to"))
            if concept and text:
                labels.setdefault(concept, text)
    return labels
