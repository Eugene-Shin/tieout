"""표준 입력으로 받은 파일 경로를 검증해 표준 출력에 JSON으로 적고 끝난다. sandbox.py가 띄운다."""

import json
import os
import resource
import sys
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from worker.harness.explain import Attempt, State
from worker.harness.link import LinkState
from worker.harness.model import ChatModel, Endpoint, load_endpoints
from worker.harness.pipeline import ROOT, Verification, verify_filing
from worker.harness.trace import Trace
from worker.parsing.document import DocumentFormatError
from worker.parsing.xbrl import XbrlFormatError
from worker.service.result import to_json
from worker.verifier.rule import load_rules

_MEMORY = 3 * 1024**3
_CPU_SECONDS = 150


def main() -> int:
    arguments = json.load(sys.stdin)
    _limit(with_model=arguments["model"] is not None)
    try:
        output = _verify(arguments)
    except (XbrlFormatError, DocumentFormatError, zipfile.BadZipFile) as error:
        # 오류 문장에는 파일의 내용이 섞일 수 있어 종류만 돌려준다.
        output = {"unreadable": type(error).__name__}
    json.dump(output, sys.stdout, ensure_ascii=False)
    return 0


def _limit(*, with_model: bool) -> None:
    resource.setrlimit(resource.RLIMIT_AS, (_MEMORY, _MEMORY))
    # 파일을 만들지 못하게 한다. 표준 출력은 파이프라 영향이 없다.
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if not with_model:
        resource.setrlimit(resource.RLIMIT_CPU, (_CPU_SECONDS, _CPU_SECONDS))


def _verify(arguments: dict[str, Any]) -> dict[str, Any]:
    name = arguments["model"]
    model = ChatModel(_endpoint(name)) if name else None
    trace = Trace(private=arguments["private"])
    body = Path(arguments["body"]) if arguments["body"] else None
    found = verify_filing(Path(arguments["xbrl"]), body, trace, model)
    attempts = list(_attempts(found))
    return {
        "result": to_json(found, load_rules(ROOT), model=name),
        "traceId": trace.id,
        "trace": trace.dumps(),
        "modelSeconds": sum(attempt.reply.seconds for attempt in attempts),
        "modelFailed": any(e.state is State.FAILED for e in found.explanations.values())
        or any(link.state is LinkState.FAILED for link in found.links),
    }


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
