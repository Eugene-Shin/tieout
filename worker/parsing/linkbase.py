"""XBRL 링크베이스와 역할 정의를 읽는다."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from lxml import etree

LINK = "http://www.xbrl.org/2003/linkbase"
XLINK = "http://www.w3.org/1999/xlink"
SUMMATION_ARCROLES = frozenset(
    {
        "http://www.xbrl.org/2003/arcrole/summation-item",
        "https://xbrl.org/2023/arcrole/summation-item",
    }
)
STANDARD_LABEL = "http://www.xbrl.org/2003/role/label"


class XbrlFormatError(ValueError):
    """XBRL 압축 파일의 구조가 예상과 다르다."""


@dataclass(frozen=True, slots=True)
class Arc:
    """계산 링크베이스의 관계 하나: total에 weight × concept를 더한다."""

    role_uri: str
    total: str
    concept: str
    order: Decimal
    weight: Decimal
    priority: int = 0
    prohibited: bool = False


def read_arcs(linkbase: etree._Element) -> list[Arc]:
    arcs: list[Arc] = []
    for link in linkbase.iterfind(f"{{{LINK}}}calculationLink"):
        role_uri = required(link, f"{{{XLINK}}}role")
        concepts = locators(link)
        for arc in link.iterfind(f"{{{LINK}}}calculationArc"):
            if arc.get(f"{{{XLINK}}}arcrole") not in SUMMATION_ARCROLES:
                continue
            try:
                arcs.append(
                    Arc(
                        role_uri=role_uri,
                        total=concepts[required(arc, f"{{{XLINK}}}from")],
                        concept=concepts[required(arc, f"{{{XLINK}}}to")],
                        order=Decimal(arc.get("order", "1")),
                        weight=Decimal(required(arc, "weight")),
                        priority=int(arc.get("priority", "0")),
                        prohibited=arc.get("use") == "prohibited",
                    )
                )
            except (KeyError, ValueError, InvalidOperation) as error:
                raise XbrlFormatError(f"{arc.sourceline}행의 계산 관계를 읽을 수 없다") from error
    return arcs


def resolve_arcs(arcs: Iterable[Arc]) -> list[Arc]:
    """XBRL 2.1 3.5.3.9.7.5의 금지와 우선순위 규칙.

    역할, 두 항목, order, weight가 같으면 같은 관계다. 우선순위가 가장 높은 것이 이기고,
    우선순위가 같으면 금지가 이긴다.
    """
    groups: dict[tuple[str, str, str, Decimal, Decimal], list[Arc]] = defaultdict(list)
    for arc in arcs:
        groups[(arc.role_uri, arc.total, arc.concept, arc.order, arc.weight)].append(arc)
    strongest = (max(group, key=lambda a: (a.priority, a.prohibited)) for group in groups.values())
    return [arc for arc in strongest if not arc.prohibited]


def read_role_names(schema: etree._Element) -> dict[str, str]:
    return {
        required(role, "roleURI"): (role.findtext(f"{{{LINK}}}definition") or "").strip()
        for role in schema.iter(f"{{{LINK}}}roleType")
    }


def read_labels(linkbase: etree._Element) -> dict[str, str]:
    labels: dict[str, str] = {}
    for link in linkbase.iterfind(f"{{{LINK}}}labelLink"):
        concepts = locators(link)
        texts = {
            required(label, f"{{{XLINK}}}label"): " ".join((label.text or "").split())
            for label in link.iterfind(f"{{{LINK}}}label")
            if label.get(f"{{{XLINK}}}role") == STANDARD_LABEL
        }
        for arc in link.iterfind(f"{{{LINK}}}labelArc"):
            concept = concepts.get(required(arc, f"{{{XLINK}}}from"))
            text = texts.get(required(arc, f"{{{XLINK}}}to"))
            if concept and text:
                labels.setdefault(concept, text)
    return labels


def locators(link: etree._Element) -> dict[str, str]:
    return {
        required(loc, f"{{{XLINK}}}label"): required(loc, f"{{{XLINK}}}href").rpartition("#")[2]
        for loc in link.iterfind(f"{{{LINK}}}loc")
    }


def required(element: etree._Element, attribute: str) -> str:
    value = element.get(attribute)
    if value is None:
        raise XbrlFormatError(f"{element.tag} 요소에 {attribute} 속성이 없다")
    return value
