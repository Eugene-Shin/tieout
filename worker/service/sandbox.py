"""공시 파일을 따로 띄운 프로세스에서 검증한다.

남이 만든 파일을 읽으므로 메모리, 시간, 파일 쓰기를 제한하고 DB 비밀번호와 인증키를 넘기지 않는다.
한 건이 죽거나 멈춰도 워커는 계속 돈다.
"""

import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

# 실제 공시는 몇 초 안에 끝난다. 2,000쪽이 넘는 공시도 1분을 넘지 않았다.
CODE_TIMEOUT = 180
# 모델의 답은 오래 걸린다. 이 시간이 지나면 새로 묻지 않고 돌아온다.
MODEL_SECONDS = 600
# 묻고 있던 답까지 기다리는 시간. 이것도 넘기면 멈춘다. 그때까지의 답은 이미 넘겨받았다.
MODEL_TIMEOUT = MODEL_SECONDS + 1800
# 자식 프로세스에 넘기는 환경 변수. 나머지는 넘기지 않는다.
_PASSED = ("PATH", "LANG", "LC_ALL", "TZ", "TIEOUT_REPORTS", "TIEOUT_MODEL_NOTES")
_MODEL_PASSED = (
    "TIEOUT_MODEL_URL",
    "TIEOUT_MODEL_KEY",
    "TIEOUT_MODEL_QUESTIONS",
    "TIEOUT_MODEL_TOKENS_PER_MINUTE",
    "TIEOUT_MODEL_AT_ONCE",
    "SSL_CERT_FILE",
    "HTTPS_PROXY",
)


class Reason(StrEnum):
    # 알고 있는 형식이 아니거나 필요한 표가 없다.
    UNREADABLE = "UNREADABLE"
    # 올린 파일의 종류나 수가 맞지 않는다. 까닭은 화면에 그대로 보여 준다.
    REFUSED = "REFUSED"
    # 시간이나 메모리를 넘겼거나 프로그램이 멈췄다.
    CRASHED = "CRASHED"


class VerificationFailed(Exception):
    """검증을 끝내지 못했다. 메시지에 파일의 내용을 담지 않는다."""

    def __init__(self, reason: Reason, detail: str, model_seconds: float = 0) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail
        # 답을 받지 못했어도 GPU는 썼을 수 있다. 지출 한도에 넣는다.
        self.model_seconds = model_seconds


@dataclass(frozen=True, slots=True)
class Job:
    """받은 공시(xbrl, body)이거나 공시 전에 올린 파일(uploaded)이다."""

    xbrl: Path | None = None
    body: Path | None = None
    model: str | None = None
    # 전에 받아 둔 모델의 답. 같은 질문은 다시 묻지 않는다.
    answers: Mapping[str, Any] = field(default_factory=dict)
    # 무슨 파일인지 모른다. 여는 것부터 따로 띄운 프로세스에서 한다.
    # model과 함께 주면 묻지 않고 물을 것을 모아 돌려준다.
    uploaded: tuple[Path, ...] = ()


@dataclass(frozen=True, slots=True)
class Outcome:
    result: dict[str, Any]
    trace_id: str
    trace: str
    # 모델이 답하는 데 걸린 시간의 합.
    model_seconds: float
    # 모델 서버가 답하지 않아 묻지 못한 것이 있는지.
    model_failed: bool
    # 올린 파일에서 찾지 못한 것(pipeline.Gap). 파일의 내용은 없다.
    gaps: tuple[str, ...] = ()
    # 묻지 못한 까닭이 모델 서버의 하루 한도인지.
    model_limited: bool = False
    # 공시 전 파일에서 모은 질문({"key", "messages"}). 비어 있으면 결과가 끝난 것이다.
    questions: tuple[Mapping[str, Any], ...] = ()
    # 모델 서버에 보낸 질문과 답을 받지 못한 질문의 수(counted.py).
    model_counts: tuple[int, int] = (0, 0)


# 검증하는 동안 나오는 소식. 물을 질문의 수({"questions"})이거나
# 받은 답({"asked", "key", "reply"})이다.
type Listener = Callable[[Mapping[str, Any]], None]


def verify(job: Job, listen: Listener = lambda _: None) -> Outcome:
    asks = job.model is not None and not job.uploaded
    names = _PASSED + (_MODEL_PASSED if asks else ("TIEOUT_MODEL_QUESTIONS",))
    arguments = {
        "xbrl": str(job.xbrl) if job.xbrl else None,
        "body": str(job.body) if job.body else None,
        "model": job.model,
        "uploaded": [str(path) for path in job.uploaded],
        "answers": job.answers,
        "seconds": MODEL_SECONDS,
    }
    started = time.monotonic()

    def crashed(detail: str) -> VerificationFailed:
        spent = time.monotonic() - started if asks else 0
        return VerificationFailed(Reason.CRASHED, detail, spent)

    process = subprocess.Popen(
        [sys.executable, "-I", "-m", "worker.service.verify_once"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        # 오류 출력에는 파일의 내용이 섞일 수 있어 읽지 않는다.
        stderr=subprocess.DEVNULL,
        env={name: os.environ[name] for name in names if name in os.environ},
    )
    is_late = threading.Event()

    def stop() -> None:
        is_late.set()
        process.kill()

    timer = threading.Timer(MODEL_TIMEOUT if asks else CODE_TIMEOUT, stop)
    timer.start()
    output: dict[str, Any] = {}
    try:
        with process:
            try:
                output = _listen(process, json.dumps(arguments).encode(), listen)
            except BaseException:
                process.kill()
                raise
    finally:
        timer.cancel()
    if is_late.is_set():
        raise crashed("시간 초과")
    if process.returncode != 0:
        raise crashed(f"종료 코드 {process.returncode}")
    if "refused" in output:
        raise VerificationFailed(Reason.REFUSED, output["refused"])
    if "unreadable" in output:
        raise VerificationFailed(Reason.UNREADABLE, output["unreadable"])
    return Outcome(
        result=output["result"],
        trace_id=output["traceId"],
        trace=output["trace"],
        model_seconds=output["modelSeconds"],
        model_failed=output["modelFailed"],
        gaps=tuple(output.get("gaps", ())),
        model_limited=output.get("modelLimited", False),
        questions=tuple(output.get("questions", ())),
        model_counts=tuple(output.get("modelCounts", (0, 0))),
    )


def _listen(process: subprocess.Popen[bytes], sent: bytes, listen: Listener) -> dict[str, Any]:
    """마지막 줄은 결과이고 그 앞의 줄은 소식이다."""
    if process.stdin is None or process.stdout is None:
        raise ValueError("파이프가 없다")
    with suppress(BrokenPipeError), process.stdin as pipe:
        pipe.write(sent)
    output: dict[str, Any] = {}
    for line in process.stdout:
        if not line.endswith(b"\n"):
            break  # 쓰다가 멈췄다.
        if output:
            listen(output)
        output = json.loads(line)
    return output
