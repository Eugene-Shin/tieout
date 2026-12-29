"""표준 입력으로 받은 파일 경로를 검증해 표준 출력에 JSON으로 적고 끝난다. sandbox.py가 띄운다."""

import json
import os
import resource
import sys
import zipfile
from collections.abc import Iterator, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from worker.harness.explain import Attempt
from worker.harness.model import DAILY_LIMIT, ChatModel, Endpoint, Reply, load_endpoints
from worker.harness.patience import OVER_LIMIT, PatientModel
from worker.harness.pipeline import ROOT, Gap, Verification, unanswered, verify_filing
from worker.harness.trace import Trace
from worker.parsing.document import DocumentFormatError
from worker.parsing.kisa import KisaFormatError, SecurityDisclosure, load_disclosures
from worker.parsing.xbrl import XbrlFormatError
from worker.service.classify import Upload, UploadRefused, classify, refuse_different
from worker.service.filing import not_open, open_reports
from worker.service.result import security_to_json, to_json
from worker.verifier.applicability import report_kind
from worker.verifier.certificate import verify_certificates
from worker.verifier.finding import Finding
from worker.verifier.ratio import verify_ratios
from worker.verifier.rule import Check, Report, Rule, load_rules

_MEMORY = 3 * 1024**3
_CPU_SECONDS = 150
# 공시 하나에 모델에 묻는 질문의 수. 0이면 모두 묻는다.
_MOST_QUESTIONS = int(os.environ.get("TIEOUT_MODEL_QUESTIONS") or 100)

# 파일에 적힌 보고서를 받으려면 켜야 하는 설정(filing.open_reports).
_SETTINGS = {Report.HALF: {"HALF"}, Report.QUARTER: {"Q1", "Q3"}}


def main() -> int:
    arguments = json.load(sys.stdin)
    _limit(with_model=arguments["model"] is not None)
    try:
        output = _verify(arguments)
    except UploadRefused as error:
        output = {"refused": str(error)}
    except (XbrlFormatError, DocumentFormatError, KisaFormatError, zipfile.BadZipFile) as error:
        # 오류 문장에는 파일의 내용이 섞일 수 있어 종류만 돌려준다.
        output = {"unreadable": type(error).__name__}
    _say(output)
    return 0


def _limit(*, with_model: bool) -> None:
    resource.setrlimit(resource.RLIMIT_AS, (_MEMORY, _MEMORY))
    # 파일을 만들지 못하게 한다. 표준 출력은 파이프라 영향이 없다.
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if not with_model:
        resource.setrlimit(resource.RLIMIT_CPU, (_CPU_SECONDS, _CPU_SECONDS))


def _verify(arguments: dict[str, Any]) -> dict[str, Any]:
    if arguments["uploaded"]:
        return _verify_upload(classify([Path(path) for path in arguments["uploaded"]]))
    name = arguments["model"]
    model = _model(name, arguments) if name else None
    trace = Trace()
    body = Path(arguments["body"]) if arguments["body"] else None
    found = verify_filing(
        Path(arguments["xbrl"]),
        body,
        trace,
        model,
        expect=lambda questions: _say({"questions": min(questions, _MOST_QUESTIONS or questions)}),
    )
    attempts = list(_attempts(found))
    failures = set(unanswered(found.explanations, found.links)) - {OVER_LIMIT}
    return {
        "result": to_json(found, load_rules(ROOT), model=name),
        "traceId": trace.id,
        "trace": trace.dumps(),
        "modelSeconds": sum(attempt.reply.seconds for attempt in attempts),
        "modelFailed": bool(failures),
        "modelLimited": DAILY_LIMIT in failures,
    }


def _verify_upload(upload: Upload) -> dict[str, Any]:
    """아직 공시하지 않은 파일. 모델에 묻지 않고 기록도 남기지 않는다."""
    rules = load_rules(ROOT)
    gaps: tuple[Gap, ...] = ()
    if upload.xbrl or upload.body:
        found = verify_filing(upload.xbrl, upload.body, Trace(private=True), audits=upload.audits)
        report, gaps = found.normalized.report, found.gaps
        kind = report_kind(report)
        if kind in _SETTINGS and _SETTINGS[kind].isdisjoint(open_reports()):
            raise UploadRefused(not_open())
        if upload.cover:
            mine = (report.entity, report.metadata.period)
            refuse_different([mine, (upload.cover.company, upload.cover.period)])
        result = to_json(found, rules)
    else:
        rows = load_disclosures(upload.security) if upload.security else ()
        security = [rule for rule in rules if Report.SECURITY in rule.applies_to.reports]
        findings = [finding for rule in security for finding in _verify_security(rows, rule)]
        result = security_to_json(findings, rules)
    return {
        "result": result,
        "traceId": "",
        "trace": "",
        "modelSeconds": 0,
        "modelFailed": False,
        "gaps": gaps,
    }


def _verify_security(rows: Sequence[SecurityDisclosure], rule: Rule) -> tuple[Finding, ...]:
    if rule.check in (Check.KISA_CERTIFICATE_LENGTH, Check.KISA_CERTIFICATE_YEAR):
        return verify_certificates(rows, rule)
    return verify_ratios(rows, rule)


def _model(name: str, arguments: dict[str, Any]) -> PatientModel:
    endpoint = _endpoint(name)

    def keep(key: str, reply: Reply) -> None:
        _say({"asked": model.questions, "key": key, "reply": asdict(reply)})

    model = PatientModel(
        ChatModel(endpoint),
        endpoint,
        known={key: Reply(**reply) for key, reply in arguments["answers"].items()},
        keep=keep,
        most=_MOST_QUESTIONS,
        tokens_per_minute=int(os.environ.get("TIEOUT_MODEL_TOKENS_PER_MINUTE") or 0),
        seconds=arguments["seconds"],
    )
    return model


def _say(message: dict[str, Any]) -> None:
    """sandbox.py가 한 줄씩 읽는다."""
    print(json.dumps(message, ensure_ascii=False), flush=True)


def _endpoint(name: str) -> Endpoint:
    """주소와 키는 배포할 때마다 달라 환경 변수로 바꿀 수 있다."""
    endpoint = load_endpoints()[name]
    if url := os.environ.get("TIEOUT_MODEL_URL"):
        endpoint = endpoint.model_copy(update={"url": url})
    if os.environ.get("TIEOUT_MODEL_KEY"):
        endpoint = endpoint.model_copy(update={"key_env": "TIEOUT_MODEL_KEY"})
    return endpoint


def _attempts(found: Verification) -> Iterator[Attempt]:
    # 같은 줄의 당기와 전기는 한 번 물은 답을 함께 쓴다.
    unique = {id(e): e for e in found.explanations.values()}
    for explanation in unique.values():
        yield from explanation.attempts
    for link in found.links:
        yield from link.attempts


if __name__ == "__main__":
    sys.exit(main())
