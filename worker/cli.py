"""명령줄 도구. 인증키는 환경 변수 OPENDART_API_KEY로만 받는다."""

import argparse
import os
import sys
import zipfile
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from worker.collectors.opendart import DartError, OpenDartClient, ReportCode
from worker.normalize.schema import Normalized, normalize, total_assets
from worker.normalize.taxonomy import TaxonomyError, load_taxonomies
from worker.parsing.body import FilingBody, load_body
from worker.parsing.model import XbrlReport
from worker.parsing.notes import FilingNotes, load_notes
from worker.parsing.xbrl import XbrlFormatError, load_report
from worker.verifier.calculation import verify_calculations
from worker.verifier.cross_statement import verify_links
from worker.verifier.finding import Finding, Verdict
from worker.verifier.note_amount import verify_note_amounts
from worker.verifier.rule import Check, Rule, RuleError, load_rules

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "data" / "raw" / "opendart"


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "corps":
            return _corps(args.name)
        if args.command == "fetch":
            return _fetch(args.rcept_no, ReportCode[args.report])
        report = load_report(args.file)
        if args.command == "relations":
            return _relations(report)
        normalized = normalize(report, load_taxonomies(ROOT))
        if args.command == "info":
            return _info(normalized)
        body = load_body(args.body) if args.body else None
        notes = load_notes(args.body) if args.body else None
        return _verify(normalized, body, notes, args.all)
    except BrokenPipeError:
        # `| head`처럼 받는 쪽이 먼저 닫힌 경우. 종료할 때 다시 쓰려다 나는 오류도 막는다.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    except (DartError, RuleError, TaxonomyError, XbrlFormatError, ValueError, OSError) as error:
        print(f"오류: {error}", file=sys.stderr)
    except zipfile.BadZipFile:
        print("오류: 압축 파일이 아니다", file=sys.stderr)
    return 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tieout", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    corps = commands.add_parser("corps", help="상장사 고유번호를 이름으로 찾는다")
    corps.add_argument("name")

    fetch = commands.add_parser("fetch", help="접수번호로 XBRL 원본과 공시 본문을 받는다")
    fetch.add_argument("rcept_no")
    fetch.add_argument("--report", choices=[code.name for code in ReportCode], default="ANNUAL")

    relations = commands.add_parser("relations", help="계산 관계 목록을 출력한다")
    relations.add_argument("file", type=Path)

    info = commands.add_parser("info", help="문서 정보와 표준 이름이 없는 항목을 출력한다")
    info.add_argument("file", type=Path)

    verify = commands.add_parser("verify", help="합계와 표 간 연결을 검증한다")
    verify.add_argument("file", type=Path)
    verify.add_argument(
        "--body", type=Path, help="공시 본문 압축 파일. 있으면 불일치를 대조하고 주석 표를 읽는다"
    )
    verify.add_argument("--all", action="store_true", help="일치한 항목도 출력한다")
    return parser


def _client() -> OpenDartClient:
    api_key = os.environ.get("OPENDART_API_KEY", "")
    if not api_key:
        raise ValueError("환경 변수 OPENDART_API_KEY가 없다 (.env.example 참고)")
    return OpenDartClient(api_key, CACHE_DIR)


def _corps(name: str) -> int:
    with _client() as client:
        matches = [c for c in client.corp_codes() if c.stock_code and name in c.name]
    for corp in matches:
        print(f"{corp.corp_code}  {corp.stock_code}  {corp.name}")
    return 0 if matches else 1


def _fetch(rcept_no: str, report_code: ReportCode) -> int:
    with _client() as client:
        print(client.xbrl(rcept_no, report_code))
        print(client.document(rcept_no))
    return 0


def _relations(report: XbrlReport) -> int:
    role = ""
    for relation in report.relations:
        if relation.role_name != role:
            role = relation.role_name
            print(f"\n{role.split('|')[0].strip()}")
        terms = " ".join(
            f"{'-' if item.weight < 0 else '+'} {report.label(item.concept)}"
            for item in relation.items
        )
        print(f"  {report.label(relation.total)} = {terms.removeprefix('+ ')}")
    print(f"\n계산 관계 {len(report.relations)}개")
    return 0


def _taxonomy(normalized: Normalized) -> str:
    if normalized.version is None:
        return "등록되지 않은 택사노미. 표준 이름을 붙이지 못해 검증하지 못한 항목이 있다"
    return normalized.version


def _info(normalized: Normalized) -> int:
    report, metadata = normalized.report, normalized.report.metadata
    assets = total_assets(report)
    amount = f"{assets.value:,f} {assets.unit}" if assets and assets.value is not None else "-"
    print(f"보고서: {metadata.report_type or '-'} · {metadata.period or '-'}")
    print(f"시장: {metadata.market or '-'}")
    print(f"자산총계: {amount}")
    print(f"주석 태깅: {metadata.note_tagging}")
    print(f"택사노미: {_taxonomy(normalized)}")
    print(f"\n매핑 없음 {len(normalized.unmapped)}개")
    labels = {fact.location.concept: report.label(fact.concept) for fact in report.facts}
    for item in normalized.unmapped:
        print(f"  {item.concept}  {labels.get(item.concept, '-')} ({item.reason})")
    return 0


def _check(
    report: XbrlReport, body: FilingBody | None, notes: FilingNotes | None, rule: Rule
) -> tuple[Finding, ...]:
    # 새 검증 방식을 더하고 여기에 연결하지 않으면 타입 검사가 실패한다.
    match rule.check:
        case Check.CALCULATION_LINKBASE:
            return verify_calculations(report, rule)
        case Check.CROSS_STATEMENT:
            return verify_links(report, rule, body)
        case Check.NOTE_AMOUNT:
            return verify_note_amounts(report, rule, notes)
        case Check.KISA_INVESTMENT_RATIO | Check.KISA_STAFF_RATIO:
            # XBRL이 아니라 정보보호 공시를 보는 규칙이다.
            return ()


def _verify(
    normalized: Normalized, body: FilingBody | None, notes: FilingNotes | None, show_all: bool
) -> int:
    report = normalized.report
    if normalized.version is None:
        print(f"택사노미: {_taxonomy(normalized)}\n")
    findings = [
        finding for rule in load_rules(ROOT) for finding in _check(report, body, notes, rule)
    ]
    for finding in findings:
        if show_all or finding.verdict is not Verdict.CONSISTENT:
            _print_finding(finding)
    counts = Counter(finding.verdict for finding in findings)
    print(", ".join(f"{verdict.value} {counts[verdict]}건" for verdict in Verdict))
    return 1 if counts[Verdict.ERROR] else 0


def _print_finding(finding: Finding) -> None:
    where = finding.statement.split("|")[0].strip()
    print(f"[{finding.verdict.value}] {finding.total_label} · {where} · {finding.period or '-'}")
    print(f"  {finding.reason} (규칙 {finding.rule_id} v{finding.rule_version})")
    if finding.recalculation is not None:
        result = finding.recalculation
        print(f"  보고 {result.reported:,f} / 재계산 {result.expression}")
        print(f"  차이 {result.difference:,f} (허용 ±{result.tolerance.normalize():,f})")
    if finding.missing:
        print(f"  없는 항목: {', '.join(finding.missing)}")
    if finding.evidence:
        total = finding.evidence[0].location
        print(f"  원문: {total.file} {total.line}행")
        for item in finding.evidence:
            if item.location.file != total.file:
                where = f"{item.location.file} {item.location.line}행"
                print(f"  본문: {where} {item.label} {item.value:,f}")
    print()


if __name__ == "__main__":
    sys.exit(main())
