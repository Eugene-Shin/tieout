"""DART 기본 양식의 계산 관계. 옛 공시는 이 관계에서 바꾼 것만 적는다.

`python -m worker.parsing.base_taxonomy <공식 택사노미 폴더> taxonomies/calculation`으로
금융감독원 배포본(https://dart.fss.or.kr/Resource/Taxonomy/ifrs/<버전>/)을 줄여 저장한다.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Self

from lxml import etree

from worker.parsing.linkbase import Arc, XbrlFormatError, read_arcs, read_labels, read_role_names

DATA_DIR = Path(__file__).resolve().parents[2] / "taxonomies" / "calculation"
VERSIONS = ("2012-01-27", "2013-02-01", "2013-03-31", "2017-10-01", "2018-07-01", "2019-10-01")


@dataclass(frozen=True, slots=True)
class BaseTaxonomy:
    version: str
    role_names: dict[str, str]
    arcs: dict[str, tuple[Arc, ...]]
    labels: dict[str, str]

    @classmethod
    def load(cls, path: Path) -> Self:
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        concepts: list[str] = data["concepts"]
        return cls(
            version=data["version"],
            role_names={uri: role["name"] for uri, role in data["roles"].items()},
            arcs={
                uri: tuple(
                    Arc(uri, concepts[total], concepts[item], Decimal(order), Decimal(weight))
                    for total, item, order, weight in role["arcs"]
                )
                for uri, role in data["roles"].items()
            },
            labels=data["labels"],
        )


@lru_cache
def load_base(version: str) -> BaseTaxonomy | None:
    return BaseTaxonomy.load(DATA_DIR / f"dart-{version}.json") if version in VERSIONS else None


def read_base(folder: Path) -> BaseTaxonomy:
    """공식 배포본 한 버전의 재무제표 본문 계산 관계를 읽는다."""
    version = folder.name
    arcs: dict[str, tuple[Arc, ...]] = {}
    for file in sorted((folder / "ifrs_for_dart").glob(f"cal_dart_{version}_role-*.xml")):
        for arc in read_arcs(_root(file)):
            if arc.prohibited or arc.priority:
                raise XbrlFormatError(f"{file.name}: 기본 양식에 금지나 우선순위가 있다")
            arcs[arc.role_uri] = (*arcs.get(arc.role_uri, ()), arc)
    names = read_role_names(_root(folder / f"ifrs_for_dart/rol_dart_{version}.xsd"))
    used = {name for role in arcs.values() for arc in role for name in (arc.total, arc.concept)}
    labels: dict[str, str] = {}
    for file in sorted((folder / "labels").glob("lab_*-ko_*.xml")):
        labels |= {c: text for c, text in read_labels(_root(file)).items() if c in used}
    return BaseTaxonomy(version, {uri: names[uri] for uri in arcs}, arcs, labels)


def write_base(base: BaseTaxonomy, path: Path) -> None:
    concepts = sorted(
        {name for role in base.arcs.values() for arc in role for name in (arc.total, arc.concept)}
    )
    index = {concept: number for number, concept in enumerate(concepts)}
    roles = {
        uri: {
            "name": base.role_names[uri],
            "arcs": [[index[a.total], index[a.concept], str(a.order), str(a.weight)] for a in arcs],
        }
        for uri, arcs in base.arcs.items()
    }
    data = {
        "version": base.version,
        "source": f"https://dart.fss.or.kr/Resource/Taxonomy/ifrs/{base.version}/ifrs_for_dart/",
        "concepts": concepts,
        "roles": roles,
        "labels": dict(sorted(base.labels.items())),
    }
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    path.write_text(text + "\n", encoding="utf-8")


def _root(path: Path) -> etree._Element:
    parser = etree.XMLParser(
        resolve_entities=False, no_network=True, load_dtd=False, remove_comments=True
    )
    return etree.parse(path, parser).getroot()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m worker.parsing.base_taxonomy")
    parser.add_argument("official", type=Path, help="공식 택사노미를 버전별 폴더로 받은 위치")
    parser.add_argument("output", type=Path, help="쓸 위치 (taxonomies/calculation/)")
    args = parser.parse_args(argv)
    args.output.mkdir(parents=True, exist_ok=True)
    for version in VERSIONS:
        base = read_base(args.official / version)
        write_base(base, args.output / f"dart-{version}.json")
        count = sum(len(arcs) for arcs in base.arcs.values())
        print(f"{version}: 표 {len(base.arcs)}개, 관계 {count}개, 레이블 {len(base.labels)}개")
    return 0


if __name__ == "__main__":
    sys.exit(main())
