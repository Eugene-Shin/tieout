"""검증 한 건: 조회 → 검증 → 설명 → 매핑. 단계마다 기록을 남긴다."""

import hashlib
import time
import zipfile
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from worker.harness.coverage import CoverageExplainer
from worker.harness.explain import Attempt, Explanation, Model, State, explain
from worker.harness.link import Link, LinkState, link_rows
from worker.harness.model import Endpoint, ModelError, Reply
from worker.harness.note_link import link_notes
from worker.harness.patience import Collector
from worker.harness.trace import Trace
from worker.normalize.schema import Normalized, normalize
from worker.normalize.taxonomy import load_taxonomies
from worker.parsing.audited import AuditedStatements, load_audited
from worker.parsing.body import FilingBody, load_body
from worker.parsing.document import (
    REPORT_NAMES,
    DocumentFormatError,
    read_cover,
    read_document,
)
from worker.parsing.model import NoteTagging, ReportMetadata, Scope, XbrlReport
from worker.parsing.notes import FilingNotes, load_notes
from worker.parsing.section import Sections
from worker.parsing.statements import FilingStatements, load_statements
from worker.parsing.xbrl import load_report
from worker.verifier.applicability import not_applicable
from worker.verifier.audited_amount import verify_audited_amounts
from worker.verifier.calculation import verify_calculations
from worker.verifier.confirmed_year import hold_errors
from worker.verifier.coverage import CoverageTables
from worker.verifier.cross_statement import verify_links
from worker.verifier.finding import Finding
from worker.verifier.note_amount import verify_note_amounts
from worker.verifier.reconciliation import (
    verify_line_items,
    verify_profit_reconciliations,
    verify_profit_statements,
)
from worker.verifier.rule import Check, Report, Rule, load_rules
from worker.verifier.source_amount import verify_source_amounts
from worker.verifier.standard import in_force
from worker.verifier.table import SumTables
from worker.verifier.table_shift import verify_statement_scopes, verify_statement_units
from worker.verifier.tagged_note import verify_tagged_notes
from worker.verifier.written_unit import verify_note_units, verify_summary_units

ROOT = Path(__file__).resolve().parents[2]
_USAGE = ("prompt_tokens", "completion_tokens", "cost")


class NamedModel(Model, Protocol):
    @property
    def endpoint(self) -> Endpoint: ...


@dataclass(frozen=True, slots=True)
class _Source:
    """공시 본문 압축 파일에서 읽은 것. 파일을 주지 않았거나 읽지 못하면 비어 있다."""

    body: FilingBody | None = None
    notes: FilingNotes | None = None
    statements: FilingStatements | None = None
    audited: AuditedStatements | None = None
    problem: str = ""


class Gap(StrEnum):
    """본문에서 찾지 못한 것. 공시의 내용이 섞이지 않아 공시 전 파일에서도 세어 둘 수 있다."""

    STATEMENTS = "재무제표 없음"
    SOME_STATEMENTS = "읽지 못한 재무제표 있음"
    NOTES = "주석 표 없음"
    AUDIT = "감사보고서 없음"
    SOME_AUDIT = "읽지 못한 감사보고서 표 있음"
    BODY = "본문을 읽지 못함"


@dataclass(frozen=True, slots=True)
class Verification:
    normalized: Normalized
    # 본문을 읽지 못한 까닭. 읽었거나 주지 않았으면 빈 글자.
    body_problem: str
    findings: tuple[Finding, ...]
    # 모델에 원인이나 줄 묶음을 물을 지적만 있다. 판정은 findings의 것이고 여기서 바뀌지 않는다.
    explanations: Mapping[Finding, Explanation] = field(default_factory=dict)
    # 코드가 감사보고서나 주석에서 짝을 찾지 못한 줄을 모델에 물은 결과. findings에는 넣지 않는다.
    links: tuple[Link, ...] = ()
    gaps: tuple[Gap, ...] = ()
    # (범위, 항목)마다 회사가 재무제표에 적은 이름. 이름이 둘 이상이면 없다.
    printed_names: Mapping[tuple[Scope, str], str] = field(default_factory=dict)
    # 공시 원본의 절. 본문을 읽지 못했으면 없다.
    sections: Sections | None = None


def verify_filing(
    file: Path | None,
    body: Path | None,
    trace: Trace,
    model: NamedModel | None = None,
    audits: Sequence[Path] = (),
    prepare: Callable[[list[list[dict[str, str]]]], None] | None = None,
    *,
    ask_notes: bool = True,
) -> Verification:
    """file은 XBRL이고 없으면 본문만으로 검증한다. audits는 본문과 따로 받은 감사보고서다.

    prepare에는 묻기 전에 모델에 물을 질문을 모두 알린다. 함께 물어 두면 model이 그 답을 쓴다.
    ask_notes가 거짓이면 주석에서 짝을 찾지 못한 항목은 묻지 않고 "검증 불가"로 둔다.
    """
    started = time.monotonic()
    if file is not None:
        normalized = normalize(load_report(file), load_taxonomies(ROOT))
    elif body is not None:
        normalized = Normalized(_report_without_xbrl(body), None, ())
    else:
        raise ValueError("XBRL과 본문 가운데 하나는 있어야 한다")
    source = _read_source(body, audits)
    _record_reading(trace, file, body, normalized, source, time.monotonic() - started)

    findings: list[Finding] = []
    rules = tuple(rule for rule in load_rules(ROOT) if in_force(normalized.report, rule))
    for rule in rules:
        started = time.monotonic()
        found = hold_errors(normalized.report, rule, _check(normalized.report, source, rule))
        _record_rule(trace, rule, found, time.monotonic() - started)
        findings += found

    explanations: dict[Finding, Explanation] = {}
    links: list[tuple[Rule, Link]] = []
    if model is not None:
        # 제출 전 파일은 회사 밖으로 보내지 않는다.
        used: Model = _Blocked() if trace.private and model.endpoint.external else model
        if prepare is not None and used is model:
            collector = Collector()
            _ask(normalized.report, source, rules, findings, collector, ask_notes)
            prepare(collector.asked)
        explanations, links = _ask(normalized.report, source, rules, findings, used, ask_notes)
        for finding, explanation in _once(explanations).items():
            _record_explanation(trace, model.endpoint, finding, explanation)
        for rule, link in links:
            _record_link(trace, model.endpoint, rule, link)
    return Verification(
        normalized,
        source.problem,
        tuple(findings),
        explanations,
        tuple(link for _, link in links),
        _gaps(source) if body else (),
        _printed_names(normalized.report, source.notes) if source.notes else {},
        _sections(source),
    )


type _Asked = tuple[dict[Finding, Explanation], list[tuple[Rule, Link]]]


def _ask(
    report: XbrlReport,
    source: _Source,
    rules: Sequence[Rule],
    findings: Sequence[Finding],
    model: Model,
    ask_notes: bool,
) -> _Asked:
    """결과를 많이 바꾸는 것부터 묻는다. 질문의 상한에 걸리면 뒤의 것이 남는다."""
    (audited,) = (rule for rule in rules if rule.check is Check.AUDITED_AMOUNT)
    # 어느 기준서를 따르는지 모르는 공시에는 규칙이 둘 남지만, 주석을 비교하지 않아 묻지 않는다.
    noted = next(rule for rule in rules if rule.check is Check.NOTE_AMOUNT)
    tables = SumTables(report)
    cover = CoverageExplainer(CoverageTables(audited, source.statements, source.audited), model)
    explanations = {}
    for finding in findings:
        explanation = explain(finding, tables, model) or cover(finding)
        if explanation is not None:
            explanations[finding] = explanation
    rows = link_rows(audited, source.statements, source.audited, model)
    notes = link_notes(noted, report, source.statements, source.notes, model) if ask_notes else ()
    return explanations, [*((audited, link) for link in rows), *((noted, link) for link in notes)]


def _once(explanations: Mapping[Finding, Explanation]) -> dict[Finding, Explanation]:
    """같은 줄의 당기와 전기는 한 번 물은 답을 함께 쓴다. 비용과 질문을 두 번 세지 않는다."""
    first: dict[int, Finding] = {}
    for finding, explanation in explanations.items():
        first.setdefault(id(explanation), finding)
    return {finding: explanations[finding] for finding in first.values()}


def unanswered(explanations: Mapping[Finding, Explanation], links: Iterable[Link]) -> list[str]:
    """답을 받지 못한 질문마다 그 까닭."""
    reasons = [e.reason for e in _once(explanations).values() if e.state is State.FAILED]
    return reasons + [link.reason for link in links if link.state is LinkState.FAILED]


class _Blocked:
    def ask(self, _: list[dict[str, str]], /) -> Reply:
        raise ModelError("제출 전 파일은 외부 모델에 보내지 않음")


def _report_without_xbrl(body: Path) -> XbrlReport:
    """값은 하나도 없이, 본문이 첫머리에 적은 보고서 종류와 사업연도만 담는다."""
    cover = read_cover(read_document(body)[1])
    title = REPORT_NAMES.get(cover.code or "")
    metadata = ReportMetadata(title, None, cover.period, NoteTagging.ABSENT)
    return XbrlReport(cover.company or "", "", (), (), {}, {}, metadata)


def _printed_names(report: XbrlReport, notes: FilingNotes) -> dict[tuple[Scope, str], str]:
    # 공시 원본에는 표준 이름으로 바꾸기 전의 항목 이름이 적혀 있다.
    standard = {fact.location.concept: fact.concept for fact in report.facts}
    return {
        (scope, standard.get(concept, concept)): next(iter(item.labels))
        for (scope, concept), item in notes.printed.items()
        if len(item.labels) == 1
    }


def _sections(source: _Source) -> Sections | None:
    if source.notes is None or source.statements is None:
        return None
    cells: dict[tuple[str, str], int] = {}
    for rows in source.statements.rows.values():
        for row in rows:
            for cell in row.cells:
                if cell.context_id:
                    # 자본총계처럼 자본변동표에도 실린 값은 앞에 나온 재무상태표에서 찾게 한다.
                    cells.setdefault((row.concept, cell.context_id), row.line)
    return Sections(source.notes.file, source.notes.titles, cells)


def _gaps(source: _Source) -> tuple[Gap, ...]:
    if source.statements is None or source.notes is None or source.audited is None:
        return (Gap.BODY,)
    found = {
        Gap.STATEMENTS: not source.statements.rows,
        Gap.SOME_STATEMENTS: bool(source.statements.problems),
        Gap.NOTES: not source.notes.tables,
        Gap.AUDIT: not source.audited.files,
        Gap.SOME_AUDIT: bool(source.audited.problems),
    }
    return tuple(gap for gap, is_missing in found.items() if is_missing)


def _read_source(path: Path | None, audits: Sequence[Path] = ()) -> _Source:
    """본문을 읽지 못하면 본문 없이 나머지를 검증한다. 파일이 없는 것은 입력 실수라 멈춘다."""
    if path is None:
        return _Source()
    try:
        return _Source(
            load_body(path), load_notes(path), load_statements(path), load_audited(path, *audits)
        )
    except (DocumentFormatError, zipfile.BadZipFile) as error:
        reason = "압축 파일이 아니다" if isinstance(error, zipfile.BadZipFile) else str(error)
        return _Source(problem=reason)


def _check(report: XbrlReport, source: _Source, rule: Rule) -> tuple[Finding, ...]:
    is_xbrl_rule = Report.SECURITY not in rule.applies_to.reports
    if is_xbrl_rule and (finding := not_applicable(report, rule)):
        return (finding,)
    # 새 검증 방식을 더하고 여기에 연결하지 않으면 타입 검사가 실패한다.
    match rule.check:
        case Check.CALCULATION_LINKBASE:
            return verify_calculations(report, rule)
        case Check.CROSS_STATEMENT:
            return verify_links(report, rule, source.body)
        case Check.NOTE_AMOUNT:
            if report.note_tables:
                return verify_tagged_notes(report, rule)
            return verify_note_amounts(report, rule, source.notes)
        case Check.SOURCE_AMOUNT:
            return verify_source_amounts(report, rule, source.statements, source.audited)
        case Check.AUDITED_AMOUNT:
            return verify_audited_amounts(rule, source.statements, source.audited)
        case Check.STATEMENT_UNIT:
            return verify_statement_units(rule, source.statements, source.audited)
        case Check.STATEMENT_SCOPE:
            return verify_statement_scopes(rule, source.statements, source.audited)
        case Check.NOTE_UNIT:
            return verify_note_units(rule, source.notes, source.statements, source.audited)
        case Check.SUMMARY_UNIT:
            return verify_summary_units(rule, source.notes, source.statements, source.audited)
        case Check.PROFIT_RECONCILIATION:
            return verify_profit_reconciliations(report, rule, source.notes)
        case Check.PROFIT_STATEMENT:
            return verify_profit_statements(report, rule, source.notes)
        case Check.LINE_RECONCILIATION:
            return verify_line_items(report, rule, source.notes)
        case (
            Check.KISA_INVESTMENT_RATIO
            | Check.KISA_STAFF_RATIO
            | Check.KISA_CERTIFICATE_LENGTH
            | Check.KISA_CERTIFICATE_YEAR
        ):
            # XBRL이 아니라 정보보호 공시를 보는 규칙이다.
            return ()


def _record_reading(
    trace: Trace,
    file: Path | None,
    body: Path | None,
    normalized: Normalized,
    source: _Source,
    seconds: float,
) -> None:
    report = normalized.report
    state = "없음" if body is None else "읽지 못함" if source.problem else "읽음"
    facts = {
        "seconds": round(seconds, 3),
        "taxonomy": normalized.version,
        "values": len(report.facts),
        "unmapped": len(normalized.unmapped),
        "body": state,
    }
    content = {
        "file": file.name if file else None,
        "sha256": _digest(file) if file else None,
        "body_file": body.name if body else None,
        "body_sha256": _digest(body) if body else None,
        "body_problem": source.problem,
        "entity": report.entity,
        "report_type": report.metadata.report_type,
        "period": report.metadata.period,
        "unmapped": [asdict(item) for item in normalized.unmapped],
    }
    trace.add("조회", facts, content)


def _record_rule(trace: Trace, rule: Rule, found: tuple[Finding, ...], seconds: float) -> None:
    facts = {
        "seconds": round(seconds, 3),
        "rule": rule.id,
        "version": rule.version,
        "tier": rule.tier,
        "verdicts": dict(Counter(finding.verdict for finding in found)),
    }
    trace.add("검증", facts, {"findings": [asdict(finding) for finding in found]})


def _record_explanation(
    trace: Trace, endpoint: Endpoint, finding: Finding, result: Explanation
) -> None:
    facts = {
        "rule": finding.rule_id,
        "version": finding.rule_version,
        "model": endpoint.name,
        "max_tokens": endpoint.max_tokens,
        "options": endpoint.options,
        "state": result.state,
        "reason": result.reason,
        "attempts": _attempt_facts(result.attempts),
    }
    content = {
        "statement": finding.statement,
        "period": finding.period,
        "total": finding.total_label,
        "cause": result.cause,
        "row": result.row,
        "label": result.label,
        "note": result.note,
        "coverage": asdict(result.coverage) if result.coverage else None,
        "text": result.text,
        "attempts": _attempt_contents(result.attempts),
    }
    trace.add("설명", facts, content)


def _record_link(trace: Trace, endpoint: Endpoint, rule: Rule, link: Link) -> None:
    facts = {
        "rule": rule.id,
        "version": rule.version,
        "model": endpoint.name,
        "max_tokens": endpoint.max_tokens,
        "options": endpoint.options,
        "state": link.state,
        "reason": link.reason,
        "candidates": link.candidates,
        "verdicts": dict(Counter(finding.verdict for finding in link.findings)),
        "attempts": _attempt_facts(link.attempts),
    }
    content = {
        "statement": link.statement,
        "scope": link.scope,
        "label": link.label,
        "line": link.line,
        "target": link.target,
        "text": link.text,
        "findings": [asdict(finding) for finding in link.findings],
        "attempts": _attempt_contents(link.attempts),
    }
    trace.add("매핑", facts, content)


def _attempt_facts(attempts: tuple[Attempt, ...]) -> list[dict[str, Any]]:
    return [
        {
            # 서버가 실제로 쓴 모델.
            "model": attempt.reply.model,
            "seconds": attempt.reply.seconds,
            "finished": attempt.reply.finished,
            "usage": {k: attempt.reply.usage[k] for k in _USAGE if k in attempt.reply.usage},
            "problems": len(attempt.problems),
        }
        for attempt in attempts
    ]


def _attempt_contents(attempts: tuple[Attempt, ...]) -> list[dict[str, Any]]:
    return [
        {
            "asked": attempt.asked,
            "answer": attempt.reply.content,
            "problems": attempt.problems,
        }
        for attempt in attempts
    ]


def _digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()
