"""검증 결과를 화면과 API가 쓰는 JSON으로 바꾼다. 판정과 금액은 규칙 엔진의 것을 옮기기만 한다."""

import hashlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any

from worker.harness.explain import Explanation
from worker.harness.link import Link, LinkState
from worker.harness.patience import OVER_LIMIT
from worker.harness.pipeline import Verification, unanswered
from worker.parsing.model import Period, Scope
from worker.parsing.section import Sections
from worker.summary import Issue, issues, unverified
from worker.verifier.confirmed_year import is_new_year
from worker.verifier.finding import Evidence, Finding, Recalculation, Verdict
from worker.verifier.rule import Check, Report, Rule
from worker.verifier.standard import OPERATING_PROFIT, in_force

SCHEMA = 1

type Json = dict[str, Any]
# 대조표 한 줄에서 비교 방법마다 모인 비교.
type _Cells = dict[str, list[Finding]]

_COLUMNS = {
    Check.CALCULATION_LINKBASE: "sum",
    Check.CROSS_STATEMENT: "cross",
    Check.AUDITED_AMOUNT: "audited",
    Check.NOTE_AMOUNT: "note",
    Check.PROFIT_STATEMENT: "note",
    Check.SOURCE_AMOUNT: "xbrl",
}
# 계산을 어떻게 보여 줄지. 적지 않은 것은 두 금액의 비교(pair)다.
_KINDS = {
    Check.CALCULATION_LINKBASE: "sum",
    Check.PROFIT_RECONCILIATION: "sum",
    Check.LINE_RECONCILIATION: "sum",
    Check.KISA_INVESTMENT_RATIO: "ratio",
    Check.KISA_STAFF_RATIO: "ratio",
    Check.KISA_CERTIFICATE_LENGTH: "days",
    Check.KISA_CERTIFICATE_YEAR: "days",
}
# 대조표의 주요 계정. 회사마다 쓰는 항목이 달라 후보를 함께 적는다.
_ACCOUNTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("현금및현금성자산", ("ifrs-full_CashAndCashEquivalents",)),
    (
        "매출채권",
        (
            "dart_ShortTermTradeReceivable",
            "ifrs-full_CurrentTradeReceivables",
            "ifrs-full_TradeAndOtherCurrentReceivables",
        ),
    ),
    ("재고자산", ("ifrs-full_Inventories",)),
    ("유동자산", ("ifrs-full_CurrentAssets",)),
    ("유형자산", ("ifrs-full_PropertyPlantAndEquipment",)),
    (
        "무형자산",
        (
            "ifrs-full_IntangibleAssetsOtherThanGoodwill",
            "ifrs-full_IntangibleAssetsAndGoodwill",
        ),
    ),
    ("자산총계", ("ifrs-full_Assets",)),
    ("부채총계", ("ifrs-full_Liabilities",)),
    ("이익잉여금", ("ifrs-full_RetainedEarnings",)),
    ("자본총계", ("ifrs-full_Equity",)),
    ("매출액", ("ifrs-full_Revenue",)),
    ("판매비와관리비", ("dart_TotalSellingGeneralAdministrativeExpenses",)),
    ("영업이익", ("dart_OperatingIncomeLoss",)),
    # 종전 기준의 영업이익과 범위가 달라 다른 계정으로 보인다.
    ("영업이익(제1118호)", (OPERATING_PROFIT,)),
    ("세전이익", ("ifrs-full_ProfitLossBeforeTax",)),
    ("당기순이익", ("ifrs-full_ProfitLoss",)),
)
_CLOSING_CASH = "dart_CashAndCashEquivalentsAtEndOfPeriodCf"
# 심한 판정이 앞이다. 검증 불가는 같은 칸에 비교한 결과가 하나도 없을 때만 보인다.
_SEVERITY = (
    Verdict.ERROR,
    Verdict.POSSIBLE,
    Verdict.REVIEW,
    Verdict.CONSISTENT,
    Verdict.NOT_VERIFIABLE,
)
# 이름 끝의 주석 번호와 단위. 예: "매출채권 (주4,5,7)", "기본주당이익 (단위 : 원)"
_LABEL_TAIL = re.compile(r"\s*\((?:주\s*[\d,\s.()-]+|단위\s*:[^)]*)\)\s*$")
# 검증 불가 사유마다 보여 주는 항목의 수.
_SHOWN_ITEMS = 20


def to_json(
    verification: Verification,
    rules: Sequence[Rule],
    *,
    model: str | None = None,
    asks_notes: bool = True,
) -> Json:
    # 다른 기준서의 규칙은 이 공시에 쓰지 않았으므로 "비교할 것이 없었던 규칙"에도 넣지 않는다.
    rules = [rule for rule in rules if in_force(verification.normalized.report, rule)]
    checks = {rule.id: rule.check for rule in rules}
    verification = _with_printed_names(verification, checks)
    findings, linked = _with_links(verification)
    found = issues(findings)
    ids = {finding: number for number, issue in enumerate(found, 1) for finding in issue}
    report = verification.normalized.report
    metadata = report.metadata
    matrix, cells = _matrix(findings, checks, ids, linked)
    result = _result(findings, found, rules, verification.explanations, linked) | {
        "report": metadata.report_type,
        "period": _period(metadata.period),
        "taxonomy": verification.normalized.version,
        "bodyProblem": verification.body_problem,
        # 아직 확인하지 않은 새 사업연도. 이런 공시에는 "오류"를 내지 않는다고 알린다.
        "newYear": metadata.period.end.year
        if metadata.period and is_new_year(report, rules)
        else None,
        "model": model,
        # 질문의 상한을 넘어 모델에 묻지 않은 항목의 수. 판정은 모델이 없을 때와 같다.
        "modelUnasked": unanswered(verification.explanations, verification.links).count(OVER_LIMIT),
        # AI 분석이 주석에서 짝을 찾지 못한 항목도 묻는지. 화면이 묻지 않을 것을 권하지 않게 한다.
        "asksNotes": asks_notes,
        "matched": _matched(verification.links, checks, ids),
        "matrix": matrix,
    }
    details = _details(findings, checks, ids, linked, cells, report.label)
    if verification.sections:
        sections = _section_names(findings, verification, verification.sections)
        _add_sections([result, details], sections)
    return _with_details(result, details)


def _section_names(
    findings: Sequence[Finding], verification: Verification, sections: Sections
) -> dict[tuple[str, int], str]:
    """근거로 쓴 줄마다 DART 목차에서 찾아갈 절의 이름."""
    explanations = verification.explanations.values()
    coverages = [f.coverage for f in findings] + [e.coverage for e in explanations]
    evidence = [
        *(item for finding in findings for item in finding.evidence),
        *(item for coverage in coverages if coverage for item in coverage.evidence),
    ]
    places = [item.location for item in evidence]
    places += [table.location for finding in findings for table in finding.tables]
    return {(place.file, place.line): name for place in places if (name := sections.of(place))}


def _add_sections(value: object, sections: Mapping[tuple[str, int], str]) -> None:
    """파일과 줄이 적힌 곳마다 그 줄이 있는 절의 이름을 더한다."""
    if isinstance(value, list):
        for item in value:
            _add_sections(item, sections)
    elif isinstance(value, dict):
        for item in value.values():
            _add_sections(item, sections)
        if name := sections.get((value.get("file", ""), value.get("line", 0))):
            value["section"] = name


def _with_printed_names(verification: Verification, checks: Mapping[str, Check]) -> Verification:
    """주석과 비교한 계정을 XBRL 표준 이름 대신 회사가 재무제표에 적은 이름으로 바꾼다."""
    names = {key: clean_label(name) for key, name in verification.printed_names.items()}
    # 두 계정의 이름이 같으면(유동과 비유동의 "리스부채") 어느 것인지 알 수 없어 그대로 둔다.
    used = Counter((scope, name) for (scope, _), name in names.items())

    def named(finding: Finding) -> Finding:
        if checks.get(finding.rule_id) is not Check.NOTE_AMOUNT or finding.scope is None:
            return finding
        name = names.get((finding.scope, finding.total_concept), "")
        if used[finding.scope, name] != 1:
            return finding
        evidence = finding.evidence
        if evidence:
            evidence = (replace(evidence[0], label=name), *evidence[1:])
        return replace(finding, total_label=name, evidence=evidence)

    return replace(
        verification,
        findings=tuple(map(named, verification.findings)),
        explanations={named(f): e for f, e in verification.explanations.items()},
        links=tuple(
            replace(link, findings=tuple(map(named, link.findings))) for link in verification.links
        ),
    )


def _with_links(verification: Verification) -> tuple[list[Finding], dict[Finding, Link]]:
    """모델이 이은 줄은 "검증 불가" 대신 그 줄을 비교한 판정으로 보인다."""
    findings = list(verification.findings)
    linked: dict[Finding, Link] = {}
    for link in verification.links:
        if link.state is not LinkState.LINKED:
            continue
        for finding in findings:
            if finding.verdict is Verdict.NOT_VERIFIABLE and _is_row_of(finding, link):
                findings.remove(finding)
                break
        findings += link.findings
        linked |= dict.fromkeys(link.findings, link)
    return findings, linked


def _is_row_of(finding: Finding, link: Link) -> bool:
    compared = link.findings[0]
    return (finding.rule_id, finding.statement, finding.scope, finding.total_label) == (
        compared.rule_id,
        compared.statement,
        compared.scope,
        compared.total_label,
    )


def security_to_json(findings: Sequence[Finding], rules: Sequence[Rule]) -> Json:
    """정보보호 공시 엑셀의 결과. 한 파일에 여러 회사가 있을 수 있어 줄마다 따로 적는다."""
    found = [(finding,) for finding in findings if finding.group]
    result: Json = _result(findings, found, rules, {}, {}) | {
        "report": Report.SECURITY,
        "period": None,
        "taxonomy": None,
        "bodyProblem": "",
        "newYear": None,
        "model": None,
        "modelUnasked": 0,
        "asksNotes": False,
        "matched": [],
        "matrix": None,
    }
    checks = {rule.id: rule.check for rule in rules}
    return _with_details(result, _details(findings, checks, {}, {}, [], str))


def _result(
    findings: Sequence[Finding],
    found: Sequence[Issue],
    rules: Sequence[Rule],
    explanations: Mapping[Finding, Explanation],
    linked: Mapping[Finding, Link],
) -> Json:
    checks = {rule.id: rule.check for rule in rules}
    counts = Counter(finding.verdict for finding in findings)
    return {
        "schema": SCHEMA,
        "rules": [{"id": rule.id, "version": rule.version} for rule in rules],
        "counts": {
            "consistent": counts[Verdict.CONSISTENT],
            "issues": len(found),
            "errors": sum(issue[0].verdict is Verdict.ERROR for issue in found),
            "unverifiable": counts[Verdict.NOT_VERIFIABLE],
        },
        "issues": _issues(found, findings, checks, explanations, linked),
        "consistent": _consistent(findings),
        "unverifiable": _unverifiable(findings),
    }


# ── 지적사항 ──────────────────────────────────────────────


def _issues(
    found: Sequence[Issue],
    findings: Iterable[Finding],
    checks: Mapping[str, Check],
    explanations: Mapping[Finding, Explanation],
    linked: Mapping[Finding, Link],
) -> list[Json]:
    related: dict[Hashable, list[Finding]] = defaultdict(list)
    for finding in findings:
        if finding.verdict is Verdict.CONSISTENT:
            related[_same_row(finding)].append(finding)
    return [
        _issue(number, issue, related, checks, explanations)
        | {"link": _link(linked, issue[0], checks[issue[0].rule_id])}
        for number, issue in enumerate(found, 1)
    ]


def _issue(
    number: int,
    issue: Issue,
    related: Mapping[Hashable, Sequence[Finding]],
    checks: Mapping[str, Check],
    explanations: Mapping[Finding, Explanation],
) -> Json:
    first = issue[0]
    # 다른 기간이 맞았다는 사실도 판단의 근거라 함께 싣는다.
    others = related.get(_same_row(first), ())
    explanation = next((explanations[f] for f in issue if f in explanations), None)
    coverage = next((f.coverage for f in issue if f.coverage), None)
    return {
        "id": number,
        "verdict": first.verdict,
        "group": first.group,
        "cause": first.cause,
        "account": clean_label(first.total_label),
        "statement": first.statement.split("|")[0].strip(),
        "scope": first.scope,
        "rule": first.rule_id,
        "concept": None if _is_equity_cell(first) else _concept(first),
        "kind": "sum" if _note_table(first) else _KINDS.get(checks[first.rule_id], "pair"),
        "periods": [_finding(finding) for finding in (*issue, *others)],
        "coverage": {"note": coverage.note, "lines": _lines(coverage.evidence)}
        if coverage
        else None,
        "explanation": _explanation(explanation) if explanation else None,
    }


def _same_row(finding: Finding) -> Hashable:
    first = finding.evidence[0] if finding.evidence else None
    line = first.location.line if first else 0
    # 정보보호 공시는 회사마다 한 줄이고 항목 이름이 모두 같다. 인증은 한 줄에 여럿 적고
    # 이름도 같을 수 있어 기간까지 적힌 이름으로 가린다.
    row = (line, first and first.label) if finding.period is None else finding.total_concept or line
    return finding.rule_id, finding.statement, row


def _finding(finding: Finding) -> Json:
    result = _printed(finding)
    return {
        "rule": finding.rule_id,
        "period": _period(finding.period),
        "verdict": finding.verdict,
        "reason": finding.reason,
        "reported": _amount(result.reported) if result else None,
        "computed": _amount(result.computed) if result else None,
        "difference": _amount(result.difference) if result else None,
        "tolerance": _amount(result.tolerance) if result else None,
        "expression": result.expression if result else None,
        "noteTable": _note_table(finding),
        "lines": _lines(finding.evidence),
        "missing": list(finding.missing),
    }


def _printed(finding: Finding) -> Recalculation | None:
    """부호를 떼고 비교한 금액을 원문에 적힌 부호로 되돌린다. 판정은 이미 끝나 바뀌지 않는다."""
    result = finding.recalculation
    part = finding.evidence[1] if len(finding.evidence) > 1 else None
    if not result or not part or part.printed is None or part.printed == part.value:
        return result
    # 둘 다 음수로 적혔으면 차이도 부호를 살려 뺀 값이다. 부호가 서로 다르면 크기의 차이로 둔다.
    difference = -result.difference if result.reported < 0 else result.difference
    return replace(result, computed=part.printed, difference=difference)


def _note_table(finding: Finding) -> str | None:
    """상세 태깅된 주석의 세부 금액을 더해 비교했으면 그 주석 표의 이름."""
    result = finding.recalculation
    if not result or not result.expression.startswith("주석 ") or len(finding.evidence) < 2:
        return None
    part = finding.evidence[1]
    # 이름으로 찾은 주석 줄은 본문 문서에서 읽어 XBRL context가 없다.
    if not part.location.context_id:
        return None
    return result.expression.partition(f": {part.label} ")[0]


def _is_audited_sum(finding: Finding, check: Check) -> bool:
    """감사보고서의 세부 줄 여럿을 더해 비교했는지."""
    return check is Check.AUDITED_AMOUNT and len(finding.evidence) > 2


def _lines(evidence: Iterable[Evidence]) -> list[Json]:
    return [
        {
            "label": clean_label(item.label),
            "weight": _amount(item.weight),
            "value": _amount(item.value if item.printed is None else item.printed),
            "file": item.location.file,
            "line": item.location.line,
        }
        for item in evidence
    ]


def _explanation(explanation: Explanation) -> Json:
    coverage = explanation.coverage
    return {
        "state": explanation.state,
        "reason": explanation.reason,
        "cause": explanation.cause,
        "label": explanation.label,
        "note": explanation.note,
        "text": explanation.text,
        "coverage": {"note": coverage.note, "lines": _lines(coverage.evidence)}
        if coverage
        else None,
    }


def _link(linked: Mapping[Finding, Link], finding: Finding, check: Check) -> Json | None:
    """모델이 이름이 다른 두 줄을 같은 계정으로 이었으면 그 답."""
    link = linked.get(finding)
    if link is None:
        return None
    return {"target": _linked_name(link, check), "text": link.text}


def _linked_name(link: Link, check: Check) -> str:
    # 주석은 주석 줄에서 본문 계정을 고른다. 고른 이름이 지적의 이름이라 주석 줄을 보인다.
    return clean_label(link.label if check is Check.NOTE_AMOUNT else link.target)


def _matched(
    links: Iterable[Link], checks: Mapping[str, Check], ids: Mapping[Finding, int]
) -> list[Json]:
    """모델이 이은 두 줄의 금액이 일치한 것. 지적이 된 것은 그 지적에 적혀 있어 뺀다."""
    matched = []
    for link in links:
        if link.state is not LinkState.LINKED or any(f in ids for f in link.findings):
            continue
        first = next((f for f in link.findings if f.verdict is Verdict.CONSISTENT), None)
        if first is None:
            continue
        name = _linked_name(link, checks[first.rule_id])
        matched.append(
            {
                "rule": first.rule_id,
                "account": clean_label(first.total_label),
                "statement": first.statement.split("|")[0].strip(),
                "scope": first.scope,
                "target": name,
                "path": [_joined(part) for part in link.path] or ["감사보고서", name],
                # 두 금액을 화면에서 맞춰 볼 수 있게 비교한 기간마다 적는다.
                "periods": [
                    {
                        "period": _period(finding.period),
                        "reported": _amount(result.reported),
                        "computed": _amount(result.computed),
                        "difference": _amount(result.difference),
                    }
                    for finding in link.findings
                    if finding.verdict is Verdict.CONSISTENT and (result := _printed(finding))
                ],
            }
        )
    return matched


def _joined(name: str) -> str:
    """칸을 채우려고 벌려 적은 이름을 붙인다. `당 기 말`은 `당기말`이다."""
    parts = name.split()
    return "".join(parts) if all(len(part) == 1 for part in parts) else name


# ── 대조표 ────────────────────────────────────────────────


@dataclass(frozen=True)
class _Table:
    """한 재무제표의 당기 또는 그 앞 기간에서 계정마다 모은 비교."""

    cells: dict[str, _Cells] = field(default_factory=lambda: defaultdict(lambda: defaultdict(list)))
    names: dict[str, str] = field(default_factory=dict)
    amounts: dict[str, Decimal] = field(default_factory=dict)

    def put(self, column: str, finding: Finding) -> None:
        concept = _concept(finding)
        self.cells[concept][column].append(finding)
        shown = next((e for e in finding.evidence if e.concept == concept), None)
        if shown is not None:
            self.amounts.setdefault(concept, shown.value)
        self.names.setdefault(concept, clean_label(finding.total_label))


def _matrix(
    findings: Sequence[Finding],
    checks: Mapping[str, Check],
    ids: Mapping[Finding, int],
    linked: Mapping[Finding, Link],
) -> tuple[Json | None, list[tuple[_Cells, _Cells]]]:
    """연결과 별도 재무제표마다 당기와 전기에서 계정마다 비교 방법별 판정을 모은다.

    뒤의 값은 줄마다 당기와 전기의 칸에 모인 비교 전부다.
    """
    compared = [f for f in findings if checks[f.rule_id] in _COLUMNS and f.scope]
    ends = [f.period.end for f in compared if f.period]
    if not ends:
        return None, []
    end = max(ends)
    # 짝을 찾지 못한 줄에는 기간이 없어 당기에 둔다.
    # 최근 기간을 앞에 두어 전기의 금액이 바로 앞 기간의 것이 되게 한다.
    dated = sorted(
        ((f.period.end if f.period else end, f) for f in compared), key=lambda p: p[0], reverse=True
    )
    tables: dict[Scope, tuple[_Table, _Table]] = {}
    for day, finding in dated:
        if finding.scope:
            pair = tables.setdefault(finding.scope, (_Table(), _Table()))
            pair[day != end].put(_COLUMNS[checks[finding.rule_id]], finding)

    rows = []
    gathered = []
    scopes = sorted(tables, key=list(Scope).index)
    for scope in scopes:
        now, before = tables[scope]
        names = now.names | {c: n for c, n in before.names.items() if c not in now.names}
        accounts = [
            (name, found[0])
            for name, candidates in _ACCOUNTS
            if (found := [c for t in (now, before) for c in candidates if c in t.amounts])
        ]
        # 주요 계정이 아니어도 지적이 있으면 보인다.
        used = {concept for _, concept in accounts}
        accounts += [
            (name, concept)
            for concept, name in names.items()
            if concept not in used
            and any(f in ids for t in (now, before) for c in t.cells[concept].values() for f in c)
        ]
        for name, concept in accounts:
            rows.append(
                {
                    "account": name,
                    "scope": scope,
                    **_side(now, concept, ids, linked),
                    "before": _side(before, concept, ids, linked),
                }
            )
            gathered.append((now.cells[concept], before.cells[concept]))
    return {"scope": scopes[0], "period": str(end), "rows": rows}, gathered


def _side(
    table: _Table, concept: str, ids: Mapping[Finding, int], linked: Mapping[Finding, Link]
) -> Json:
    amount = table.amounts.get(concept)
    return {
        "amount": None if amount is None else _amount(amount),
        "cells": {c: _cell(found, ids, linked) for c, found in table.cells[concept].items()},
    }


def _cell(
    found: Sequence[Finding], ids: Mapping[Finding, int], linked: Mapping[Finding, Link]
) -> Json:
    """가장 심한 판정을 보이고, 맞지 않은 까닭이 더 있으면 그 수를 함께 적는다."""
    worst = min(found, key=lambda finding: _SEVERITY.index(finding.verdict))
    # 한 지적에 여러 비교가 모인 것은 한 번만 센다.
    reasons = {ids.get(f, f) for f in found if f.verdict is not Verdict.CONSISTENT}
    return {
        "verdict": worst.verdict,
        "issue": ids.get(worst),
        "issues": sorted({ids[f] for f in found if f in ids}),
        "linked": worst in linked,
        "others": len(reasons - {ids.get(worst, worst)}),
    }


def _concept(finding: Finding) -> str:
    """이 비교가 확인한 계정. 자본변동표의 열은 재무상태표 쪽 항목으로 센다."""
    concept = finding.total_concept
    moved = concept.endswith("Member") or concept == _CLOSING_CASH
    compared = finding.verdict is not Verdict.NOT_VERIFIABLE and len(finding.evidence) > 1
    return finding.evidence[1].concept if moved and compared else concept


# ── 일치와 검증 불가 ──────────────────────────────────────


def _consistent(findings: Iterable[Finding]) -> list[Json]:
    counts = Counter(f.rule_id for f in findings if f.verdict is Verdict.CONSISTENT)
    return [{"rule": rule, "count": count} for rule, count in counts.most_common()]


def _unverifiable(findings: Sequence[Finding]) -> list[Json]:
    items: dict[tuple[str, str], list[str]] = defaultdict(list)
    for finding in findings:
        if finding.verdict is Verdict.NOT_VERIFIABLE:
            shown = items[finding.rule_id, finding.reason]
            scope = f" ({finding.scope})" if finding.scope else ""
            name = clean_label(finding.total_label) + scope
            if len(shown) < _SHOWN_ITEMS and name not in shown:
                shown.append(name)
    return [
        {"rule": rule, "reason": reason, "count": count, "items": items[rule, reason]}
        for rule, reasons in unverified(findings).items()
        for reason, count in reasons.most_common()
    ]


# ── 비교한 항목 전부 ──────────────────────────────────────


def _details(
    findings: Sequence[Finding],
    checks: Mapping[str, Check],
    ids: Mapping[Finding, int],
    linked: Mapping[Finding, Link],
    cells: Sequence[tuple[_Cells, _Cells]],
    label: Callable[[str], str],
) -> Json:
    """일치와 검증 불가를 한 건씩. 수천 건이라 결과와 따로 저장하고 볼 때만 읽는다."""
    known = _known_amounts(findings)
    listed = [finding for finding in findings if finding not in ids]
    places = {id(finding): place for place, finding in enumerate(listed)}

    def opened(row: _Cells) -> Json:
        return {
            column: {
                "issues": sorted({ids[f] for f in found if f in ids}),
                "items": [places[id(f)] for f in found if f not in ids],
            }
            for column, found in row.items()
        }

    return {
        "items": [
            _detail(finding, checks[finding.rule_id], known, label)
            | (
                {"link": _linked_name(linked[finding], checks[finding.rule_id])}
                if finding in linked
                else {}
            )
            for finding in listed
        ],
        # 대조표의 줄마다 칸에 모인 지적의 번호와 위 목록의 자리.
        "cells": [opened(now) | {"before": opened(before)} for now, before in cells],
    }


def _with_details(result: Json, details: Json) -> Json:
    """둘을 따로 읽는 화면이 서로 다른 검증의 것을 섞지 않게 같은 표시를 남긴다."""
    text = json.dumps(details, ensure_ascii=False)
    key = hashlib.sha256(text.encode()).hexdigest()[:16]
    return result | {"detailsKey": key, "details": details | {"key": key}}


def _detail(
    finding: Finding,
    check: Check,
    known: Mapping[tuple[str, Scope | None], Mapping[Period, Evidence]],
    label: Callable[[str], str],
) -> Json:
    result = _printed(finding)
    amounts: Mapping[Period, Evidence] = {}
    if finding.verdict is Verdict.NOT_VERIFIABLE:
        amounts = known.get((finding.total_concept, finding.scope), {})
    note_table = _note_table(finding)
    detail = {
        "rule": finding.rule_id,
        "kind": "sum"
        if note_table or _is_audited_sum(finding, check)
        else _KINDS.get(check, "pair"),
        "verdict": finding.verdict,
        # 같은 계정의 다른 비교를 찾을 때 쓴다. 이름은 표마다 다르게 적기도 한다.
        "concept": None if _is_equity_cell(finding) else _concept(finding) or None,
        "account": clean_label(finding.total_label),
        "statement": finding.statement.split("|")[0].strip(),
        "scope": finding.scope,
        "period": _period(finding.period),
        "reason": finding.reason,
        "reported": _amount(result.reported) if result else None,
        "computed": _amount(result.computed) if result else None,
        "difference": _amount(result.difference) if result else None,
        "tolerance": _amount(result.tolerance) if result else None,
        # 날짜 계산만 식을 보인다. 나머지는 lines로 알 수 있다.
        "expression": result.expression if result and _KINDS.get(check) == "days" else None,
        "noteTable": note_table,
        "lines": _lines(finding.evidence),
        # 검증하지 못한 항목이 재무제표에는 얼마로 적혀 있는지. 다른 비교에서 읽은 값이다.
        "amounts": [
            {
                "period": _period(period),
                "value": _amount(found.value),
                "file": found.location.file,
                "line": found.location.line,
            }
            for period, found in sorted(amounts.items(), key=lambda item: item[0].end, reverse=True)
            if finding.period in (None, period)
        ],
        "missing": [clean_label(label(name)) for name in finding.missing],
        "tables": [
            {"label": place.label, "file": place.location.file, "line": place.location.line}
            for place in finding.tables
        ],
    }
    return {name: value for name, value in detail.items() if value not in (None, [])}


def _known_amounts(
    findings: Iterable[Finding],
) -> dict[tuple[str, Scope | None], dict[Period, Evidence]]:
    known: dict[tuple[str, Scope | None], dict[Period, Evidence]] = defaultdict(dict)
    for finding in findings:
        if _is_equity_cell(finding):
            continue
        first = finding.evidence[0] if finding.evidence else None
        if first and finding.period and first.concept and first.concept == finding.total_concept:
            known[finding.total_concept, finding.scope].setdefault(finding.period, first)
    return known


def _is_equity_cell(finding: Finding) -> bool:
    """자본변동표의 한 칸. 자본금 열에도 자본총계의 항목 이름이 붙어 그 계정의 금액이 아니다."""
    return "자본변동표" in finding.statement and " / " in finding.total_label


# ── 값 ────────────────────────────────────────────────────


def clean_label(label: str) -> str:
    while (shorter := _LABEL_TAIL.sub("", label)) != label:
        label = shorter
    return label


def _amount(value: Decimal) -> str:
    """자릿수를 잃지 않게 글자로 적고, 지수 표기를 쓰지 않는다."""
    text = f"{value:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _period(period: Period | None) -> str | None:
    return str(period) if period else None
