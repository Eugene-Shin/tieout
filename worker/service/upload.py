"""공시 전 파일을 검증하는 HTTP 서버. `python -m worker.service.upload`로 띄운다.

파일을 여는 곳이라 다른 것과 떼어 놓는다. 이 서버에는 DB 비밀번호와 인증키가 없고, 배포할 때는
밖으로 나가는 네트워크와 디스크가 없는 컨테이너에서 띄운다(compose.yaml). API 서버만 부른다.

요청: POST /verify, 본문은 파일들을 이어 붙인 것, X-Sizes는 파일마다의 크기(예: 1200,3400).
POST /analyze는 이용자가 AI 분석에 동의한 파일이다. 본문 끝에 지금까지 받은 모델의 답(JSON)을 붙이고
X-Answers에 그 크기를 적는다. 물을 것이 남았으면 결과 대신 questions를 돌려준다.
"""

import json
import logging
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from worker.service import sandbox
from worker.service.sandbox import Job, Reason, VerificationFailed

logger = logging.getLogger("worker.service.upload")

PORT = 8090
# XBRL, 사업보고서, 감사보고서, 연결감사보고서.
MAX_FILES = 4
MAX_FILE_BYTES = 30 * 1024 * 1024
# 한 건이 메모리를 3GB까지 쓸 수 있어 한꺼번에 하는 수를 묶는다.
_AT_ONCE = 2
_READ_SECONDS = 30
# 자리가 날 때까지 기다리는 시간. API 서버도 한꺼번에 받는 수를 묶는다.
_WAIT_SECONDS = 60
_MESSAGES = {
    Reason.UNREADABLE: "파일의 재무제표를 읽지 못했습니다. 알고 있는 형식이 아닙니다.",
    Reason.CRASHED: "검증을 끝내지 못했습니다. 잠시 뒤 다시 시도해 주세요.",
}


class Handler(BaseHTTPRequestHandler):
    timeout = _READ_SECONDS
    _turns = threading.BoundedSemaphore(_AT_ONCE)

    def do_GET(self) -> None:
        self._answer(200 if self.path == "/health" else 404, {})

    def do_POST(self) -> None:
        sizes = _sizes(self.headers.get("X-Sizes", ""))
        answers = _sizes(self.headers.get("X-Answers", ""))
        model = os.environ.get("TIEOUT_MODEL") if self.path == "/analyze" and answers else None
        if (self.path != "/verify" and not model) or not sizes:
            self._answer(400, {})
            return
        if not self._turns.acquire(timeout=_WAIT_SECONDS):
            self._answer(503, {})
            return
        try:
            self._answer(200, self._verify(sizes, model, answers))
        finally:
            self._turns.release()

    def _verify(self, sizes: list[int], model: str | None, answers: list[int]) -> dict[str, Any]:
        with tempfile.TemporaryDirectory() as folder:
            paths = []
            for number, size in enumerate(sizes, 1):
                path = Path(folder) / f"파일{number}.xlsx"
                path.write_bytes(self.rfile.read(size))
                paths.append(path)
            try:
                known = json.loads(self.rfile.read(answers[0])) if model else {}
                done = sandbox.verify(Job(uploaded=tuple(paths), model=model, answers=known))
            except VerificationFailed as error:
                logger.info("검증하지 못함: %s", error.reason)
                refused = error.reason is Reason.REFUSED
                return {
                    "failure": _MESSAGES.get(error.reason, error.detail),
                    # 파일을 잘못 고른 것이라 다른 파일로 다시 할 수 있다.
                    "refused": refused,
                }
            if done.gaps:
                # 어떤 파일에서 막히는지 알아야 고칠 수 있다. 정해 둔 이름만 적는다.
                logger.info("본문에서 찾지 못함: %s", ", ".join(done.gaps))
            if done.questions:
                return {"questions": done.questions}
            return {"result": done.result}

    def _answer(self, status: int, body: dict[str, Any]) -> None:
        content = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, format: str, *args: object) -> None:
        """요청마다 남기는 기본 로그를 끈다."""


def _sizes(header: str) -> list[int]:
    """맞지 않으면 빈 목록."""
    parts = header.split(",")
    if len(parts) > MAX_FILES or not all(
        p.isascii() and p.isdigit() and len(p) < 10 for p in parts
    ):
        return []
    sizes = [int(part) for part in parts]
    return sizes if all(0 < size <= MAX_FILE_BYTES for size in sizes) else []


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
