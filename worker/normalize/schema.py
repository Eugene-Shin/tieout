"""보고서의 항목 이름을 표준 이름으로 바꾼다. 값과 원문 위치는 바꾸지 않는다.

공식 정의로 확인한 항목만 표준 이름을 쓴다. 나머지는 이유와 함께 "매핑 없음"으로 남긴다.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from enum import StrEnum

from worker.normalize.taxonomy import Taxonomy
from worker.parsing.model import CalculationRelation, Context, Fact, TaggedTable, XbrlReport

_COMPANY_NAMESPACE = re.compile(r"http://dart\.fss\.or\.kr/taxonomy/\d{4}-\d{2}-\d{2}/(entity\d+)")


class Reason(StrEnum):
    """매핑 없음의 이유."""

    EXTENSION = "회사가 만든 항목"
    NOT_IN_REFERENCE = "기준 버전에 없는 항목"
    DEFINITION_DIFFERS = "기준 버전과 정의가 다른 항목"
    BOTH_REPORTED = "옛 항목과 바뀐 항목을 함께 쓴 보고서"
    UNREGISTERED = "등록되지 않은 택사노미"


@dataclass(frozen=True, slots=True)
class Unmapped:
    # 공시에 적힌 이름.
    concept: str
    reason: Reason


@dataclass(frozen=True, slots=True)
class Normalized:
    report: XbrlReport
    # 매핑표를 찾지 못하면 None.
    version: str | None
    unmapped: tuple[Unmapped, ...]


def normalize(report: XbrlReport, taxonomies: Iterable[Taxonomy]) -> Normalized:
    taxonomy = _find(report, taxonomies)
    used = _used_concepts(report)
    names = _Names(report.namespaces, taxonomy, used)
    contexts = {
        c.id: _context(c, names) for c in {f.context.id: f.context for f in report.facts}.values()
    }
    return Normalized(
        report=replace(
            report,
            facts=tuple(_fact(fact, contexts, names) for fact in report.facts),
            relations=tuple(_relation(relation, names) for relation in report.relations),
            labels={names.of(concept): text for concept, text in report.labels.items()},
            note_tables=tuple(_table(table, names) for table in report.note_tables),
        ),
        version=taxonomy.version if taxonomy else None,
        unmapped=tuple(
            Unmapped(concept, reason)
            for concept in sorted(used)
            if (reason := names.reason(concept)) is not None
        ),
    )


def total_assets(report: XbrlReport) -> Fact | None:
    """회사 규모를 나누는 기준이 되는 기말 자산총계. 연결이 있으면 연결을 쓴다."""
    if report.metadata.period is None:
        return None
    end = report.metadata.period.end
    for member in ("ifrs-full_ConsolidatedMember", "ifrs-full_SeparateMember"):
        for fact in report.facts:
            if (
                fact.concept == "ifrs-full_Assets"
                and (fact.context.period.start, fact.context.period.end) == (None, end)
                and [m for _, m in fact.context.dimensions] == [member]
            ):
                return fact
    return None


class _Names:
    """한 보고서에서 쓰는 이름 변환."""

    def __init__(
        self, namespaces: dict[str, str], taxonomy: Taxonomy | None, used: frozenset[str]
    ) -> None:
        # `full_ifrs-depr`처럼 밑줄이 든 접두어가 있어 긴 것부터 맞춰 본다.
        self._prefixes = sorted(namespaces, key=len, reverse=True)
        self._namespaces = namespaces
        self._taxonomy = taxonomy
        self._resolved: dict[str, tuple[str, Reason | None]] = {}
        self._used = {self._official_name(concept) for concept in used}

    def of(self, concept: str) -> str:
        return self._resolve(concept)[0]

    def reason(self, concept: str) -> Reason | None:
        return self._resolve(concept)[1]

    def has_prefix(self, text: str) -> bool:
        return self._split(text) is not None

    def _split(self, concept: str) -> tuple[str, str] | None:
        """이름공간과 이름."""
        for prefix in self._prefixes:
            if concept.startswith(f"{prefix}_"):
                return self._namespaces[prefix], concept.removeprefix(f"{prefix}_")
        return None

    def _official_name(self, concept: str) -> str | None:
        """이 버전의 매핑표에서 쓰는 이름. 등록된 이름공간이 아니면 None."""
        found = self._split(concept)
        if found is None or self._taxonomy is None:
            return None
        prefix = self._taxonomy.namespaces.get(found[0])
        return f"{prefix}_{found[1]}" if prefix else None

    def _resolve(self, concept: str) -> tuple[str, Reason | None]:
        if concept not in self._resolved:
            self._resolved[concept] = self._look_up(concept)
        return self._resolved[concept]

    def _look_up(self, concept: str) -> tuple[str, Reason | None]:
        namespace, local = self._split(concept) or ("", concept)
        company = _COMPANY_NAMESPACE.fullmatch(namespace)
        if company and concept == f"{company[1]}_{local}":
            return concept, Reason.EXTENSION
        # 표준 이름과 겹쳐 보이지 않게 이름공간을 붙인다.
        qualified = f"{{{namespace}}}{local}"
        official = self._official_name(concept)
        if official is None or self._taxonomy is None:
            return qualified, Reason.UNREGISTERED
        if official in self._taxonomy.not_in_reference:
            return qualified, Reason.NOT_IN_REFERENCE
        if official in self._taxonomy.definition_differs:
            return qualified, Reason.DEFINITION_DIFFERS
        renamed = self._taxonomy.renamed.get(official)
        if renamed is None:
            return official, None
        if renamed in self._used:
            # 두 항목을 하나로 합치면 같은 금액을 두 번 더할 수 있다.
            return qualified, Reason.BOTH_REPORTED
        return renamed, None


def _find(report: XbrlReport, taxonomies: Iterable[Taxonomy]) -> Taxonomy | None:
    """IFRS 이름공간은 여러 DART 버전이 함께 쓰므로 dart 이름공간으로 버전을 정한다."""
    dart = report.namespaces.get("dart")
    return next((t for t in taxonomies if t.namespaces.get(dart or "") == "dart"), None)


def _used_concepts(report: XbrlReport) -> frozenset[str]:
    dimensions = {pair for fact in report.facts for pair in fact.context.dimensions}
    prefixes = tuple(f"{prefix}_" for prefix in report.namespaces)
    return frozenset(
        {fact.concept for fact in report.facts}
        | {relation.total for relation in report.relations}
        | {item.concept for relation in report.relations for item in relation.items}
        | {axis for axis, _ in dimensions}
        | {member for _, member in dimensions if member.startswith(prefixes)}
    )


def _context(context: Context, names: _Names) -> Context:
    return replace(
        context,
        dimensions=frozenset(
            # typedMember의 값은 항목 이름이 아니라 회사가 적은 글이다.
            (names.of(axis), names.of(member) if names.has_prefix(member) else member)
            for axis, member in context.dimensions
        ),
    )


def _fact(fact: Fact, contexts: dict[str, Context], names: _Names) -> Fact:
    return replace(fact, concept=names.of(fact.concept), context=contexts[fact.context.id])


def _relation(relation: CalculationRelation, names: _Names) -> CalculationRelation:
    return replace(
        relation,
        total=names.of(relation.total),
        items=tuple(replace(item, concept=names.of(item.concept)) for item in relation.items),
    )


def _table(table: TaggedTable, names: _Names) -> TaggedTable:
    return replace(
        table,
        items=frozenset(map(names.of, table.items)),
        children={names.of(c): tuple(map(names.of, below)) for c, below in table.children.items()},
        defaults={names.of(axis): names.of(member) for axis, member in table.defaults.items()},
    )
