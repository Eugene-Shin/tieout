"""공시 파일을 따로 띄운 프로세스에서 검증한다.

남이 만든 파일을 읽으므로 메모리, 시간, 파일 쓰기를 제한하고 DB 비밀번호와 인증키를 넘기지 않는다.
한 건이 죽거나 멈춰도 워커는 계속 돈다.
"""

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

# 실제 공시는 몇 초 안에 끝난다. 2,000쪽이 넘는 공시도 1분을 넘지 않았다.
CODE_TIMEOUT = 180
# 모델에 줄을 하나씩 물어 오래 걸린다. 묻는 줄이 많은 공시는 한 시간 안에 끝나지 않을 수 있다.
MODEL_TIMEOUT = 3600
# 자식 프로세스에 넘기는 환경 변수. 나머지는 넘기지 않는다.
_PASSED = ("PATH", "LANG", "LC_ALL", "TZ", "TIEOUT_REPORTS")
_MODEL_PASSED = ("TIEOUT_MODEL_URL", "TIEOUT_MODEL_KEY", "SSL_CERT_FILE", "HTTPS_PROXY")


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
    # 무슨 파일인지 모른다. 여는 것부터 따로 띄운 프로세스에서 한다.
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


def verify(job: Job) -> Outcome:
    names = _PASSED + (_MODEL_PASSED if job.model else ())
    arguments = {
        "xbrl": str(job.xbrl) if job.xbrl else None,
        "body": str(job.body) if job.body else None,
        "model": job.model,
        "uploaded": [str(path) for path in job.uploaded],
    }
    started = time.monotonic()

    def crashed(detail: str) -> VerificationFailed:
        spent = time.monotonic() - started if job.model else 0
        return VerificationFailed(Reason.CRASHED, detail, spent)

    try:
        done = subprocess.run(
            [sys.executable, "-I", "-m", "worker.service.verify_once"],
            input=json.dumps(arguments).encode(),
            capture_output=True,
            timeout=MODEL_TIMEOUT if job.model else CODE_TIMEOUT,
            env={name: os.environ[name] for name in names if name in os.environ},
            check=False,
        )
    except subprocess.TimeoutExpired:
        # 원래 예외에는 그때까지의 출력이 붙어 있어 넘기지 않는다.
        raise crashed("시간 초과") from None
    if done.returncode != 0:
        # 오류 출력에는 파일의 내용이 섞일 수 있어 종료 코드만 남긴다.
        raise crashed(f"종료 코드 {done.returncode}")
    output = json.loads(done.stdout)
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
    )
