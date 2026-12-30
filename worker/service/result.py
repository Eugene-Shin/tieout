"""검증 결과를 화면과 API가 쓰는 JSON으로 바꾼다. 판정과 금액은 규칙 엔진의 것을 옮기기만 한다."""

import re
from collections import Counter, defaultdict
from collections.abc import Hashable, Iterable, Mapping, Sequence
from decimal import Decimal
from typing import Any

from worker.harness.explain import Explanation
from worker.harness.link import Link, LinkState
from worker.harness.patience import OVER_LIMIT
from worker.harness.pipeline import Verification, unanswered
from worker.parsing.model import Period, Scope
from worker.summary import Issue, issues, unverified
from worker.verifier.confirmed_year import is_new_year
from worker.verifier.finding import Evidence, Finding, Verdict
from worker.verifier.rule import Check, Report, Rule
from worker.verifier.standard import OPERATING_PROFIT, in_force

SCHEMA = 1

type Json = dict[str, Any]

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
    findings, linked = _with_links(verification)
    checks = {rule.id: rule.check for rule in rules}
    found = issues(findings)
    ids = {finding: number for number, issue in enumerate(found, 1) for finding in issue}
    report = verification.normalized.report
    metadata = report.metadata
    return _result(findings, found, rules, verification.explanations, linked) | {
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
        "matrix": _matrix(findings, checks, ids, linked),
    }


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
    return _result(findings, found, rules, {}, {}) | {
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
    result = finding.recalculation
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


def _lines(evidence: Iterable[Evidence]) -> list[Json]:
    return [
        {
            "label": clean_label(item.label),
            "weight": _amount(item.weight),
            "value": _amount(item.value),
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
    return [
        {
            "rule": first.rule_id,
            "account": clean_label(first.total_label),
            "statement": first.statement.split("|")[0].strip(),
            "scope": first.scope,
            "target": _linked_name(link, checks[first.rule_id]),
        }
        for link in links
        if link.state is LinkState.LINKED
        and not any(finding in ids for finding in link.findings)
        and (first := next((f for f in link.findings if f.verdict is Verdict.CONSISTENT), None))
    ]


# ── 대조표 ────────────────────────────────────────────────


def _matrix(
    findings: Sequence[Finding],
    checks: Mapping[str, Check],
    ids: Mapping[Finding, int],
    linked: Mapping[Finding, Link],
) -> Json | None:
    """연결(없으면 별도) 재무제표의 마지막 기간에서 계정마다 비교 방법별 판정을 모은다."""
    compared = [f for f in findings if checks[f.rule_id] in _COLUMNS and f.scope and f.period]
    if not compared:
        return None
    scope = min((f.scope for f in compared if f.scope), key=list(Scope).index)
    end = max(f.period.end for f in compared if f.period)
    cells: dict[str, dict[str, Finding]] = defaultdict(dict)
    names: dict[str, str] = {}
    amounts: dict[str, Decimal] = {}
    for finding in findings:
        column = _COLUMNS.get(checks[finding.rule_id])
        # 짝을 찾지 못한 줄에는 기간이 없다.
        if column is None or finding.scope is not scope:
            continue
        if finding.period is not None and finding.period.end != end:
            continue
        concept = _concept(finding)
        known = cells[concept].get(column)
        if known is None or _SEVERITY.index(finding.verdict) < _SEVERITY.index(known.verdict):
            cells[concept][column] = finding
        shown = next((e for e in finding.evidence if e.concept == concept), None)
        if shown is not None:
            amounts.setdefault(concept, shown.value)
        names.setdefault(concept, clean_label(finding.total_label))

    rows = []
    used: set[str] = set()
    for name, candidates in _ACCOUNTS:
        for candidate in [c for c in candidates if c in amounts][:1]:
            rows.append((name, candidate))
            used.add(candidate)
    # 주요 계정이 아니어도 지적이 있으면 보인다.
    for other, found in cells.items():
        if other not in used and any(f in ids for f in found.values()):
            rows.append((names[other], other))
    return {
        "scope": scope,
        "period": str(end),
        "rows": [
            {
                "account": name,
                "amount": _amount(amounts[concept]) if concept in amounts else None,
                "cells": {
                    column: {"verdict": f.verdict, "issue": ids.get(f), "linked": f in linked}
                    for column, f in cells[concept].items()
                },
            }
            for name, concept in rows
        ],
    }


def _concept(finding: Finding) -> str:
    """이 비교가 확인한 계정. 자본변동표의 열은 재무상태표 쪽 항목으로 센다."""
    concept = finding.total_concept
    moved = concept.endswith("Member") or concept == _CLOSING_CASH
    return finding.evidence[1].concept if moved and len(finding.evidence) > 1 else concept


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
