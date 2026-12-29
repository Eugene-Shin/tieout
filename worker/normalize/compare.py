"""공식 택사노미 두 버전을 비교해 taxonomies/ 의 매핑표를 만든다.

같은 항목으로 보는 조건
- 이름, 값의 종류, 시점·기간, 차변·대변이 모두 같다.
- 또는 `dart` 항목이 없어지고 이름과 영문 레이블, 정의가 같은 `ifrs-full` 항목이 기준 버전에 있다.
"""

import argparse
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml
from lxml import etree

from worker.normalize.taxonomy import REFERENCE_VERSION

XSD = "http://www.w3.org/2001/XMLSchema"
XBRLI = "http://www.xbrl.org/2003/instance"
LINK = "http://www.xbrl.org/2003/linkbase"
XLINK = "http://www.w3.org/1999/xlink"
STANDARD_LABEL = "http://www.xbrl.org/2003/role/label"
BASE_URL = "https://dart.fss.or.kr/Resource/Taxonomy/ifrs"

# 버전마다 이름공간이 다른 스키마와 표준 접두어. 새 버전은 여기에 더한다.
_IFRS_2010 = {"ifrs-cor_2010-04-30.xsd": "ifrs-full"}
_IFRS_2021 = {"full_ifrs/full_ifrs-cor_2021-03-24.xsd": "ifrs-full"}
_IFRS_2024 = {
    "full_ifrs/full_ifrs-cor_2024-03-27.xsd": "ifrs-full",
    "deprecated/full_ifrs-depr_2024-03-27.xsd": "ifrs-full",
}
IFRS_SCHEMAS: dict[str, dict[str, str]] = {
    "2012-01-27": _IFRS_2010,
    "2013-02-01": _IFRS_2010,
    "2013-03-31": _IFRS_2010,
    "2017-10-01": _IFRS_2010,
    "2018-07-01": _IFRS_2010,
    "2019-10-01": {"full_ifrs-cor_2019-03-27.xsd": "ifrs-full"},
    "2022-12-01": _IFRS_2021,
    "2024-06-30": _IFRS_2021,
    "2026-01-31": _IFRS_2024,
    "2026-12-01": _IFRS_2024,
}
REFERENCE_LABELS = "labels/lab_full_ifrs-en_2021-03-24.xml"


@dataclass(frozen=True, slots=True)
class Element:
    type: str
    period: str | None
    balance: str | None

    @property
    def definition(self) -> tuple[str, str | None, str | None]:
        # 문자 항목은 버전마다 자료형이 textBlock, escaped, string으로 바뀌었다.
        is_text = self.type in {"stringItemType", "escapedItemType", "textBlockItemType"}
        return ("text" if is_text else self.type, self.period, self.balance)


@dataclass(frozen=True, slots=True)
class Comparison:
    renamed: dict[str, str]
    not_in_reference: list[str]
    definition_differs: list[str]


def compare(
    elements: Mapping[str, Element],
    labels: Mapping[str, str],
    reference: Mapping[str, Element],
    reference_labels: Mapping[str, str],
) -> Comparison:
    ifrs = {n.partition("_")[2].lower(): n for n in reference if n.startswith("ifrs-full_")}
    result = Comparison({}, [], [])
    for name, element in sorted(elements.items()):
        if name in reference:
            if element.definition != reference[name].definition:
                result.definition_differs.append(name)
            continue
        successor = ifrs.get(name.partition("_")[2].lower()) if name.startswith("dart_") else None
        if (
            successor is not None
            and name in labels
            and labels[name] == reference_labels.get(successor)
            and element.definition == reference[successor].definition
        ):
            result.renamed[name] = successor
        else:
            result.not_in_reference.append(name)
    return result


def read_elements(schema: Path, prefix: str) -> dict[str, Element]:
    return {
        f"{prefix}_{element.get('name')}": Element(
            type=element.get("type", "").rpartition(":")[2],
            period=element.get(f"{{{XBRLI}}}periodType"),
            balance=element.get(f"{{{XBRLI}}}balance"),
        )
        for element in _root(schema).iterfind(f"{{{XSD}}}element")
    }


def read_labels(linkbase: Path) -> dict[str, str]:
    labels: dict[str, str] = {}
    for link in _root(linkbase).iterfind(f"{{{LINK}}}labelLink"):
        concepts = {
            loc.get(f"{{{XLINK}}}label"): loc.get(f"{{{XLINK}}}href", "").rpartition("#")[2]
            for loc in link.iterfind(f"{{{LINK}}}loc")
        }
        texts = {
            label.get(f"{{{XLINK}}}label"): " ".join((label.text or "").split())
            for label in link.iterfind(f"{{{LINK}}}label")
            if label.get(f"{{{XLINK}}}role") == STANDARD_LABEL
        }
        for arc in link.iterfind(f"{{{LINK}}}labelArc"):
            text = texts.get(arc.get(f"{{{XLINK}}}to"))
            if text:
                labels[concepts[arc.get(f"{{{XLINK}}}from")]] = text
    return labels


def _root(path: Path) -> etree._Element:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    return etree.parse(path, parser).getroot()


def _schemas(version: str) -> dict[str, str]:
    return {
        f"dart_{version}.xsd": "dart",
        f"dart-gcd_{version}.xsd": "dart-gcd",
        **IFRS_SCHEMAS[version],
    }


def _read_version(folder: Path, version: str) -> tuple[dict[str, str], dict[str, Element]]:
    namespaces: dict[str, str] = {}
    elements: dict[str, Element] = {}
    for file, prefix in _schemas(version).items():
        namespaces[_root(folder / file).get("targetNamespace", "")] = prefix
        elements |= read_elements(folder / file, prefix)
    return namespaces, elements


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m worker.normalize.compare", description=__doc__)
    parser.add_argument("official", type=Path, help="공식 택사노미를 버전별 폴더로 받은 위치")
    parser.add_argument("output", type=Path, help="매핑표를 쓸 위치 (taxonomies/)")
    args = parser.parse_args(argv)
    _, reference = _read_version(args.official / REFERENCE_VERSION, REFERENCE_VERSION)
    reference_labels = read_labels(args.official / REFERENCE_VERSION / REFERENCE_LABELS)
    for version in IFRS_SCHEMAS:
        folder = args.official / version
        namespaces, elements = _read_version(folder, version)
        labels = read_labels(folder / f"labels/lab_dart-en_{version}.xml")
        result = compare(elements, labels, reference, reference_labels)
        content = {
            "version": version,
            "source": {
                "document": f"금융감독원 DART 택사노미 {version}",
                "clause": f"요소 정의({', '.join(_schemas(version))})와 영문 레이블",
                "url": f"{BASE_URL}/{version}/dart_{version}.xsd",
            },
            "namespaces": namespaces,
            "renamed": result.renamed,
            "not_in_reference": result.not_in_reference,
            "definition_differs": result.definition_differs,
        }
        text = yaml.safe_dump(content, allow_unicode=True, sort_keys=False, width=1000)
        header = "# worker/normalize/compare.py가 만든 파일. 직접 고치지 않는다.\n"
        (args.output / f"dart-{version}.yaml").write_text(header + text, encoding="utf-8")
        print(
            f"{version}: 항목 {len(elements)}개, 바뀐 이름 {len(result.renamed)}개, "
            f"기준 버전에 없음 {len(result.not_in_reference)}개, "
            f"정의가 다름 {len(result.definition_differs)}개"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
