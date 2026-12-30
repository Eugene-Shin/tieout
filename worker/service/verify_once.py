"""표준 입력으로 받은 파일 경로를 검증해 표준 출력에 JSON으로 적고 끝난다. sandbox.py가 띄운다."""

import json
import os
import resource
import sys
import zipfile
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from worker.harness.model import DAILY_LIMIT, ChatModel, Endpoint, Reply, load_endpoints
from worker.harness.patience import OVER_LIMIT, Collector, PatientModel, question_key
from worker.harness.pipeline import ROOT, Gap, unanswered, verify_filing
from worker.harness.trace import Trace
from worker.parsing.document import DocumentFormatError
from worker.parsing.kisa import KisaFormatError, SecurityDisclosure, load_disclosures
from worker.parsing.xbrl import XbrlFormatError
from worker.service.classify import Upload, UploadRefused, classify, refuse_different
from worker.service.counted import CountedPace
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
MOST_QUESTIONS = int(os.environ.get("TIEOUT_MODEL_QUESTIONS") or 100)
# 주석에서 짝을 찾지 못한 항목도 모델에 묻는지. "false"로 적을 때만 묻지 않는다.
ASK_NOTES = os.environ.get("TIEOUT_MODEL_NOTES") != "false"
# 함께 묻는 질문의 수.
AT_ONCE = int(os.environ.get("TIEOUT_MODEL_AT_ONCE") or 1)
# 모델 서버의 분당 입력 토큰 한도. 0이면 제한하지 않는다.
TOKENS_PER_MINUTE = int(os.environ.get("TIEOUT_MODEL_TOKENS_PER_MINUTE") or 0)

# 파일에 적힌 보고서를 받으려면 켜야 하는 설정(filing.open_reports).
_SETTINGS = {Report.HALF: {"HALF"}, Report.QUARTER: {"Q1", "Q3"}}


def main() -> int:
    arguments = json.load(sys.stdin)
    _limit(asks=arguments["model"] is not None and not arguments["uploaded"])
    try:
        output = _verify(arguments)
    except UploadRefused as error:
        output = {"refused": str(error)}
    except (XbrlFormatError, DocumentFormatError, KisaFormatError, zipfile.BadZipFile) as error:
        # 오류 문장에는 파일의 내용이 섞일 수 있어 종류만 돌려준다.
        output = {"unreadable": type(error).__name__}
    _say(output)
    return 0


def _limit(*, asks: bool) -> None:
    resource.setrlimit(resource.RLIMIT_AS, (_MEMORY, _MEMORY))
    # 파일을 만들지 못하게 한다. 표준 출력은 파이프라 영향이 없다.
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if not asks:
        resource.setrlimit(resource.RLIMIT_CPU, (_CPU_SECONDS, _CPU_SECONDS))


def _verify(arguments: dict[str, Any]) -> dict[str, Any]:
    if arguments["uploaded"]:
        upload = classify([Path(path) for path in arguments["uploaded"]])
        return _verify_upload(upload, arguments["model"], _known(arguments))
    name = arguments["model"]
    xbrl = Path(arguments["xbrl"])
    body = Path(arguments["body"]) if arguments["body"] else None
    trace = Trace()
    counts = 0, 0
    if name:
        pace = CountedPace(TOKENS_PER_MINUTE)
        questions = _Questions(ChatModel(endpoint_of(name), pace=pace), arguments)
        model = questions.model
        found = verify_filing(
            xbrl, body, trace, model, prepare=questions.ask_all, ask_notes=ASK_NOTES
        )
        pace.rest()
        counts = pace.take()
    else:
        found, model = verify_filing(xbrl, body, trace), None
    failures = set(unanswered(found.explanations, found.links)) - {OVER_LIMIT}
    return {
        "result": to_json(found, load_rules(ROOT), model=name, asks_notes=ASK_NOTES),
        "traceId": trace.id,
        "trace": trace.dumps(),
        "modelSeconds": model.seconds if model else 0,
        "modelFailed": bool(failures),
        "modelLimited": DAILY_LIMIT in failures,
        "modelCounts": counts,
    }


def _verify_upload(upload: Upload, name: str | None, known: dict[str, Reply]) -> dict[str, Any]:
    """아직 공시하지 않은 파일. 기록을 남기지 않는다.

    이용자가 AI 분석에 동의했으면 name이 있다. 여기서 묻지는 않고 물을 것을 모아 돌려주면, 동의를
    확인한 서비스가 묻고(draft.py) 받은 답을 known에 담아 다시 부른다.
    """
    rules = load_rules(ROOT)
    collector, model = Collector(), None
    if name:
        # 이 모델은 모으기만 하고 밖으로 보내지 않는다.
        endpoint = load_endpoints()[name].model_copy(update={"external": False})
        model = PatientModel(
            collector, endpoint, known=known, keep=lambda *_: None, most=MOST_QUESTIONS
        )
    gaps: tuple[Gap, ...] = ()
    if upload.xbrl or upload.body:
        found = verify_filing(
            upload.xbrl,
            upload.body,
            Trace(private=True),
            model,
            audits=upload.audits,
            ask_notes=ASK_NOTES,
        )
        report, gaps = found.normalized.report, found.gaps
        kind = report_kind(report)
        if kind in _SETTINGS and _SETTINGS[kind].isdisjoint(open_reports()):
            raise UploadRefused(not_open())
        if upload.cover:
            mine = (report.entity, report.metadata.period)
            refuse_different([mine, (upload.cover.company, upload.cover.period)])
        result = to_json(found, rules, model=name, asks_notes=ASK_NOTES)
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
        "questions": [
            {"key": question_key(model.endpoint, asked), "messages": asked}
            for asked in collector.asked
        ]
        if model
        else [],
    }


def _verify_security(rows: Sequence[SecurityDisclosure], rule: Rule) -> tuple[Finding, ...]:
    if rule.check in (Check.KISA_CERTIFICATE_LENGTH, Check.KISA_CERTIFICATE_YEAR):
        return verify_certificates(rows, rule)
    return verify_ratios(rows, rule)


class _Questions:
    """공시 하나의 질문을 함께 묻고, 받는 답마다 소식을 낸다."""

    def __init__(self, chat: ChatModel, arguments: dict[str, Any]) -> None:
        self._known = _known(arguments)
        self._waiting: set[str] = set()
        self._asked = 0
        self.model = PatientModel(
            chat,
            chat.endpoint,
            known=self._known,
            keep=self._keep,
            most=MOST_QUESTIONS,
            seconds=arguments["seconds"],
        )

    def ask_all(self, asked: list[list[dict[str, str]]]) -> None:
        unique = {question_key(self.model.endpoint, question): question for question in asked}
        # 상한을 넘은 것은 묻지 않는다. 앞의 것일수록 결과를 많이 바꾼다.
        questions = dict(list(unique.items())[: MOST_QUESTIONS or None])
        _say({"questions": len(questions)})
        self._waiting = questions.keys() - self._known.keys()
        self._asked = len(questions) - len(self._waiting)
        self.model.ask_all(list(questions.values()), AT_ONCE)

    def _keep(self, key: str, reply: Reply) -> None:
        # 고쳐 달라고 되물은 것은 새 질문으로 세지 않는다.
        self._asked += key in self._waiting
        _say({"asked": self._asked, "key": key, "reply": asdict(reply)})


def _known(arguments: dict[str, Any]) -> dict[str, Reply]:
    return {key: Reply(**reply) for key, reply in arguments["answers"].items()}


def _say(message: dict[str, Any]) -> None:
    """sandbox.py가 한 줄씩 읽는다."""
    print(json.dumps(message, ensure_ascii=False), flush=True)


def endpoint_of(name: str) -> Endpoint:
    """주소와 키는 배포할 때마다 달라 환경 변수로 바꿀 수 있다."""
    endpoint = load_endpoints()[name]
    if url := os.environ.get("TIEOUT_MODEL_URL"):
        endpoint = endpoint.model_copy(update={"url": url})
    if os.environ.get("TIEOUT_MODEL_KEY"):
        endpoint = endpoint.model_copy(update={"key_env": "TIEOUT_MODEL_KEY"})
    return endpoint


if __name__ == "__main__":
    sys.exit(main())
