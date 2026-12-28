"""판정을 사람이 읽는 순서로 묶는다. 판정과 금액은 바꾸지 않는다."""

from collections import Counter, defaultdict
from collections.abc import Hashable, Iterable, Sequence

from worker.verifier.finding import Finding, Group, Verdict

_GROUPS = list(Group)
_VERDICTS = list(Verdict)

type Issue = tuple[Finding, ...]


def issues(findings: Iterable[Finding]) -> tuple[Issue, ...]:
    """원인이 같은 지적을 기간끼리 묶는다. "오류"가 맨 앞이고 그 뒤는 Group 순서다."""
    merged: dict[Hashable, list[Finding]] = defaultdict(list)
    # 심한 판정이 묶음의 대표가 되게 먼저 넣는다. 정렬은 같은 판정의 순서를 지킨다.
    for finding in sorted((f for f in findings if f.group), key=_severity):
        same = next((found for found in merged.values() if _is_same_pair(found, finding)), None)
        (merged[_key(finding)] if same is None else same).append(finding)
    return tuple(
        tuple(found)
        for found in sorted(
            merged.values(), key=lambda f: (f[0].verdict is not Verdict.ERROR, _group_order(f[0]))
        )
    )


def unverified(findings: Iterable[Finding]) -> dict[str, Counter[str]]:
    """검증 불가의 수를 규칙과 이유별로 센다."""
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    for finding in findings:
        if finding.verdict is Verdict.NOT_VERIFIABLE:
            counts[finding.rule_id][finding.reason] += 1
    return dict(counts)


def _severity(finding: Finding) -> int:
    return _VERDICTS.index(finding.verdict)


def _group_order(finding: Finding) -> int:
    return _GROUPS.index(finding.group) if finding.group else len(_GROUPS)


def _key(finding: Finding) -> Hashable:
    return (
        finding.rule_id,
        finding.statement,
        finding.scope,
        # 본문에 항목 이름이 없는 공시는 줄의 위치로 항목을 가린다.
        finding.total_concept or finding.evidence[0].location.line,
        finding.verdict,
        finding.cause,
    )


def _is_same_pair(found: Sequence[Finding], finding: Finding) -> bool:
    """다른 규칙이 같은 두 금액을 가리키는지. 기말현금의 차이는 다음 해 기초현금에도 나온다."""
    return found[0].rule_id != finding.rule_id and any(
        other.scope is finding.scope
        and _amounts(other) == _amounts(finding) != set()
        and not _places(other).isdisjoint(_places(finding))
        for other in found
    )


def _amounts(finding: Finding) -> set[object]:
    result = finding.recalculation
    return {result.reported, result.computed} if result else set()


def _places(finding: Finding) -> set[tuple[str, int]]:
    return {(e.location.file, e.location.line) for e in finding.evidence}
