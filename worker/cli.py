"""명령줄 도구. 인증키는 환경 변수로만 받는다."""

import argparse
import os
import sys
import zipfile
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from worker.collectors.opendart import DartError, OpenDartClient, ReportCode
from worker.harness.explain import Explanation, State
from worker.harness.link import Link, LinkState
from worker.harness.model import ChatModel, load_endpoints
from worker.harness.pipeline import verify_filing
from worker.harness.trace import Trace
from worker.normalize.schema import Normalized, normalize, total_assets
from worker.normalize.taxonomy import TaxonomyError, load_taxonomies
from worker.parsing.model import XbrlReport
from worker.parsing.xbrl import XbrlFormatError, load_report
from worker.summary import Issue, issues, unverified
from worker.verifier.finding import Coverage, Finding, Verdict
from worker.verifier.rule import RuleError

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "data" / "raw" / "opendart"
# 검증 불가의 이유는 많은 것부터 이만큼만 보인다.
_SHOWN_REASONS = 3


@dataclass(frozen=True, slots=True)
class _Explained:
    model: str
    by_finding: Mapping[Finding, Explanation]


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "corps":
            return _corps(args.name)
        if args.command == "fetch":
            return _fetch(args.rcept_no, ReportCode[args.report])
        if args.command == "verify":
            return _verify(args)
        report = load_report(args.file)
        if args.command == "relations":
            return _relations(report)
        return _info(normalize(report, load_taxonomies(ROOT)))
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
        "--body",
        type=Path,
        help="공시 본문 압축 파일. 있으면 재무제표, 주석, 감사보고서도 비교한다",
    )
    verify.add_argument("--all", action="store_true", help="일치와 검증 불가도 하나씩 출력한다")
    verify.add_argument(
        "--model",
        choices=load_endpoints(),
        help="불일치의 원인과 이름이 다른 항목을 물을 모델(models.yaml). 외부 모델은 유료다",
    )
    verify.add_argument("--trace", type=Path, help="단계별 기록을 남길 폴더")
    verify.add_argument(
        "--private",
        action="store_true",
        help="제출 전 파일. 기록에 내용을 남기지 않고 외부 모델에 보내지 않는다",
    )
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


def _verify(args: argparse.Namespace) -> int:
    model = ChatModel(load_endpoints()[args.model]) if args.model else None
    trace = Trace(private=args.private)
    result = verify_filing(args.file, args.body, trace, model)
    # 출력이 중간에 끊겨도(`| head`) 기록은 남게 먼저 저장한다.
    saved = trace.save(args.trace) if args.trace else None
    findings = result.findings
    if result.body_problem:
        print(f"공시 본문을 읽지 못함: {result.body_problem}. 본문 없이 검증한다\n")
    if result.normalized.version is None:
        print(f"택사노미: {_taxonomy(result.normalized)}\n")
    _print_format_note(result.normalized.report)
    explained = _Explained(model.endpoint.name, result.explanations) if model else None
    _print_issues(issues(findings), explained)
    if model:
        _print_links(model.endpoint.name, result.links, show_all=args.all)
    if args.all:
        for finding in findings:
            if finding.group is None:
                _print_issue((finding,))
    else:
        _print_unverified(unverified(findings))
    if saved:
        print(f"기록: {saved}")
    counts = Counter(finding.verdict for finding in findings)
    print(", ".join(f"{verdict.value} {counts[verdict]}건" for verdict in Verdict))
    return 1 if counts[Verdict.ERROR] else 0


def _print_format_note(report: XbrlReport) -> None:
    # 2024년 반기 공시에만 나오고 모두 DART로 만든 파일이라 회사의 입력 문제로 세지 않는다.
    firm = report.namespaces.get("XBRLConsultingFirm")
    if firm is not None:
        print(
            f'참고(파일 형식): 이름공간 XBRLConsultingFirm에 URI가 아닌 글자 "{firm}"이 있음. '
            "DART 작성기가 넣은 것으로 보이며 금액 검증에는 영향이 없음\n"
        )


def _print_issues(found: Sequence[Issue], explained: _Explained | None) -> None:
    counts = Counter(issue[0].group for issue in found)
    shown = None
    for issue in found:
        if issue[0].group is not shown:
            shown = issue[0].group
            print(f"## {shown} {counts[shown]}건\n")
        _print_issue(issue, explained)


def _print_issue(issue: Issue, explained: _Explained | None = None) -> None:
    first = issue[0]
    where = first.statement.split("|")[0].strip()
    print(f"[{first.verdict.value}] {first.total_label} · {where}")
    if first.cause:
        print(f"  원인: {first.cause}")
    reason, shown = "", None
    for finding in issue:
        text = f"{finding.reason} (규칙 {finding.rule_id} v{finding.rule_version})"
        if text != reason:
            print(f"  {text}")
            reason = text
        _print_period(finding)
        explanation = explained.by_finding.get(finding) if explained else None
        # 같은 줄의 당기와 전기는 한 번만 물었으므로 한 번만 적는다.
        if explained and explanation and explanation is not shown:
            _print_explanation(explained.model, explanation)
            shown = explanation
    for note, coverage in {f.coverage.note: f.coverage for f in issue if f.coverage}.items():
        print(f"  담은 범위: {note}")
        _print_lines(coverage)
    print()


def _print_lines(coverage: Coverage) -> None:
    for item in coverage.evidence:
        print(f"    {item.location.file} {item.location.line}행 {item.label}")


def _print_explanation(model: str, explanation: Explanation) -> None:
    if explanation.coverage:
        print(f"  모델이 고른 묶음({model}, 합은 코드로 확인): {explanation.coverage.note}")
        _print_lines(explanation.coverage)
    elif explanation.state is State.POSSIBLE:
        print(f"    원인 추정({model}): {explanation.cause}, {explanation.label}")
        print(f"      {explanation.text}")
    else:
        print(f"    원인 확인 못 함: {explanation.reason}")
    if explanation.note:
        print(f"      {explanation.note}")


def _print_links(model: str, links: Sequence[Link], *, show_all: bool) -> None:
    if not links:
        return
    # 모델이 이은 것이라 아래 판정별 건수에는 더하지 않는다.
    print(f"## 모델이 이은 항목({model})\n")
    for link in links:
        found = [f for f in link.findings if show_all or f.verdict is not Verdict.CONSISTENT]
        for finding in found:
            _print_issue((finding,))
        if found and link.text:
            print(f"  이은 까닭: {link.text}\n")
    states = Counter(link.state for link in links)
    verdicts = Counter(f.verdict for link in links for f in link.findings)
    print("  " + ", ".join(f"{state} {states[state]}건" for state in LinkState if states[state]))
    if verdicts:
        shown = (f"{verdict} {verdicts[verdict]}건" for verdict in Verdict if verdicts[verdict])
        print(f"  이은 줄의 금액 비교: {', '.join(shown)}")
    print()


def _print_period(finding: Finding) -> None:
    print(f"  {finding.period or '-'}")
    if finding.recalculation is not None:
        result = finding.recalculation
        print(f"    보고 {result.reported:,f} / 재계산 {result.expression}")
        print(f"    차이 {result.difference:,f} (허용 ±{result.tolerance.normalize():,f})")
    if finding.missing:
        print(f"    없는 항목: {', '.join(finding.missing)}")
    if finding.evidence:
        total = finding.evidence[0].location
        print(f"    원문: {total.file} {total.line}행")
        for item in finding.evidence:
            if item.location.file != total.file:
                where = f"{item.location.file} {item.location.line}행"
                print(f"    본문: {where} {item.label} {item.value:,f}")


def _print_unverified(counts: Mapping[str, Counter[str]]) -> None:
    if not counts:
        return
    print("## 검증 불가 (--all로 모두 보기)\n")
    for rule_id, reasons in counts.items():
        shown = reasons.most_common(_SHOWN_REASONS)
        texts = [f"{reason} {count}건" for reason, count in shown]
        if rest := reasons.total() - sum(count for _, count in shown):
            texts.append(f"그 밖 {rest}건")
        print(f"  {rule_id} {reasons.total()}건: {', '.join(texts)}")
    print()


if __name__ == "__main__":
    sys.exit(main())
