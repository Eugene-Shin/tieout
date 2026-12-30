"""공시 전 파일에서 뽑은 질문을 모델에 묻는다. 이용자가 파일마다 동의한 것만 온다.

파일을 여는 서버(upload.py)는 밖으로 나갈 수 없어 질문만 뽑고, 묻는 일은 여기서 한다. 질문과 답에는
공시하지 않은 내용이 있어 메모리에만 두고 DB, 디스크, 로그에 남기지 않는다. 화면이 꺼지거나 닫혀도
계속 묻고, 같은 계정이 같은 파일을 다시 보내면 이어진다. 이용자가 결과를 받았거나 그만두었거나 정한
시간이 지나면 지우고, 지운 뒤에는 남은 질문도 보내지 않는다. API 서버만 부른다.
"""

import json
import logging
import threading
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from worker.harness.explain import Model
from worker.harness.model import ChatModel, DailyLimitError
from worker.harness.pace import Meter, Pace
from worker.service.verify_once import MOST_QUESTIONS, TOKENS_PER_MINUTE, endpoint_of

logger = logging.getLogger("worker.service.draft")

PORT = 8091
# 화면과 이용약관에도 적혀 있다. 시작한 지 이만큼 지나면 끝나지 않았어도 지운다.
KEPT_SECONDS = 24 * 3600
# 끝났거나 멈췄는데 이만큼 결과를 받아 가지 않으면 지운다. 화면을 보고 있으면 바로 받아 간다.
KEPT_AFTER_SECONDS = 3600
# 분석 하나가 이만큼 하면 다른 분석에 차례를 넘긴다.
_TURN_SECONDS = 600
_MAX_JOBS = 100
_MAX_FAILURES = 3
# 잘리거나 빈 답은 이만큼까지 묻고 그대로 둔다.
_MAX_TRIES = 3
# 답을 이만큼 가져가면 지운다. 같은 파일을 끝없이 다시 읽게 하지 못하게 한다.
_MAX_READS = 20
# 답을 받으면 물을 것이 바뀌기도 해 한 번에 묻는 상한의 두 배까지 받는다. 0이면 상한이 없다.
_MOST_QUESTIONS = 2 * MOST_QUESTIONS
_MAX_BYTES = 20 * 1024 * 1024
_READ_SECONDS = 30
_STOPPED = "AI 서버가 붐벼 분석이 완료되지 않았습니다. 다시 실행하면 남은 분석부터 진행합니다."
_LIMITED = "하루 사용량이 모두 차서 AI 분석이 완료되지 않았습니다. 내일 다시 실행해 주세요."


class State(StrEnum):
    WAITING = "WAITING"
    RUNNING = "RUNNING"
    # 물을 것을 모두 물었다. 이 답으로 결과를 만든다.
    ANSWERED = "ANSWERED"
    FAILED = "FAILED"


@dataclass(slots=True)
class _Job:
    owner: str
    # 같은 파일인지 알아보는 SHA-256. 내용은 되살릴 수 없다.
    file: str
    questions: dict[str, list[dict[str, str]]]
    started: float
    state: State = State.WAITING
    # 다 물었거나 멈춘 때.
    ended: float = 0
    answers: dict[str, Any] = field(default_factory=dict, repr=False)
    failure: str | None = None
    failures: int = 0
    tries: Counter[str] = field(default_factory=Counter)
    reads: int = 0
    seconds_left: float | None = None

    @property
    def left(self) -> list[str]:
        return [key for key in self.questions if key not in self.answers]

    @property
    def expires(self) -> float:
        end = self.started + KEPT_SECONDS
        if self.state in (State.ANSWERED, State.FAILED):
            return min(end, self.ended + KEPT_AFTER_SECONDS)
        return end


class Refused(Exception):
    """한 계정이 이미 분석하고 있다."""


class Full(Exception):
    """자리가 없다."""


class Drafts:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        # 먼저 넣은 것부터 한다. 차례를 넘기면 맨 뒤로 간다.
        self._jobs: dict[str, _Job] = {}
        self._running: str | None = None

    def forget(self) -> None:
        """정한 시간이 지난 것을 지운다."""
        with self._lock:
            self._forget()

    def is_wanted(self) -> bool:
        """지금 묻고 있는 분석이 아직 있는지. 서버가 붐벼 되풀이해 묻는 사이에 그만둘 수 있다."""
        with self._lock:
            self._forget()
            return self._running in self._jobs

    def add(
        self,
        owner: str,
        questions: dict[str, list[dict[str, str]]],
        file: str,
        known: str | None = None,
    ) -> str:
        """known은 답을 받아 이어서 물을 것이 더 생긴 분석이다. 받은 답은 그대로 둔다."""
        with self._lock:
            self._forget()
            if known is not None:
                job = self._find(owner, known)
                asked = len(job.answers.keys() | questions.keys())
                is_over = 0 < _MOST_QUESTIONS < asked
                if job.state is not State.ANSWERED or is_over:
                    raise KeyError(known)
                job.questions, job.state = questions, State.WAITING
                return known
            if any(job.owner == owner for job in self._jobs.values()):
                raise Refused
            if len(self._jobs) >= _MAX_JOBS:
                raise Full
            number = str(uuid4())
            self._jobs[number] = _Job(owner, file, questions, self._clock())
            return number

    def current(self, owner: str) -> str | None:
        """이 계정이 맡긴 분석. 한 번에 하나뿐이다."""
        with self._lock:
            self._forget()
            return next((n for n, job in self._jobs.items() if job.owner == owner), None)

    def status(self, owner: str, number: str) -> dict[str, Any]:
        with self._lock:
            self._forget()
            job = self._find(owner, number)
            ahead = 0
            for other, waiting in self._jobs.items():
                if other == number:
                    break
                ahead += waiting.state in (State.WAITING, State.RUNNING)
            # 기다리는 동안은 언제 시작할지 몰라 남은 시간을 말하지 않는다.
            left = job.seconds_left if job.state is State.RUNNING else None
            return {
                "id": number,
                "file": job.file,
                "keptSeconds": round(job.expires - self._clock()),
                "state": job.state,
                "questions": len(job.questions),
                "asked": len(job.questions) - len(job.left),
                "ahead": ahead if job.state is State.WAITING else 0,
                "secondsLeft": None if left is None else round(left),
                "failure": job.failure,
            }

    def answers(self, owner: str, number: str) -> dict[str, Any]:
        with self._lock:
            job = self._find(owner, number)
            if job.state is not State.ANSWERED:
                raise KeyError(number)
            job.reads += 1
            if job.reads > _MAX_READS:
                del self._jobs[number]
                raise KeyError(number)
            return dict(job.answers)

    def again(self, owner: str, number: str) -> None:
        with self._lock:
            job = self._find(owner, number)
            if job.state is State.FAILED:
                job.state, job.failure, job.failures = State.WAITING, None, 0

    def remove(self, owner: str, number: str) -> None:
        with self._lock:
            self._find(owner, number)
            del self._jobs[number]

    def remove_all(self, owner: str) -> None:
        with self._lock:
            for number in [n for n, job in self._jobs.items() if job.owner == owner]:
                del self._jobs[number]

    def run_one(self, model: Model, at_once: int = 1) -> float | None:
        """한 차례를 묻고 모델이 돈 시간을 돌려준다. 기다리는 것이 없으면 None."""
        with self._lock:
            self._forget()
            waiting = [n for n, job in self._jobs.items() if job.state is State.WAITING]
            if not waiting:
                return None
            number = waiting[0]
            job = self._jobs[number]
            job.state, self._running = State.RUNNING, number
        started, meter, received = self._clock(), Meter(self._clock), 0
        asking: set[str] = set()
        problem: Exception | None = None

        def ask_in_turn() -> None:
            nonlocal received, problem
            while True:
                with self._lock:
                    self._forget()
                    # 그만두었거나 시간이 지났으면 남은 것을 보내지 않는다.
                    if number not in self._jobs or problem is not None:
                        return
                    if self._clock() - started >= _TURN_SECONDS:
                        return
                    key = next((key for key in job.left if key not in asking), None)
                    if key is None:
                        return
                    asking.add(key)
                try:
                    reply = model.ask(job.questions[key])
                except Exception as error:
                    logger.warning("질문에 답을 받지 못함: %s", type(error).__name__)
                    problem = error
                    return
                with self._lock:
                    asking.remove(key)
                    meter.add(reply.seconds)
                    job.failures = 0
                    job.tries[key] += 1
                    is_whole = reply.finished and reply.content
                    if not is_whole and job.tries[key] < _MAX_TRIES:
                        continue
                    job.answers[key] = asdict(reply)
                    received += 1
                    job.seconds_left = (self._clock() - started) / received * len(job.left)

        with ThreadPoolExecutor(at_once) as pool:
            for turn in [pool.submit(ask_in_turn) for _ in range(at_once)]:
                turn.result()
        with self._lock:
            if problem is not None:
                self._fail(job, is_daily=isinstance(problem, DailyLimitError))
            if job.state is State.RUNNING:
                job.state = State.WAITING if job.left else State.ANSWERED
                job.ended = self._clock()
            if number in self._jobs:
                self._jobs[number] = self._jobs.pop(number)
        return meter.seconds

    def _fail(self, job: _Job, *, is_daily: bool) -> None:
        job.failures += 1
        if is_daily or job.failures >= _MAX_FAILURES:
            job.ended = self._clock()
            job.state, job.failure = State.FAILED, _LIMITED if is_daily else _STOPPED

    def _find(self, owner: str, number: str) -> _Job:
        """다른 계정의 것은 없는 것과 같다."""
        job = self._jobs.get(number)
        if job is None or job.owner != owner:
            raise KeyError(number)
        return job

    def _forget(self) -> None:
        now = self._clock()
        for number in [n for n, job in self._jobs.items() if job.expires < now]:
            del self._jobs[number]


def asker_of(name: str, is_wanted: Callable[[], bool]) -> ChatModel:
    return ChatModel(endpoint_of(name), is_wanted=is_wanted, pace=Pace(TOKENS_PER_MINUTE))


def serve(drafts: Drafts, port: int = PORT) -> ThreadingHTTPServer:
    """요청은 모두 /drafts 아래이고 owner는 API 서버가 확인한 계정이다."""

    class Handler(BaseHTTPRequestHandler):
        timeout = _READ_SECONDS

        def do_GET(self) -> None:
            owner, parts = self._address()
            match parts:
                case ["drafts"]:
                    found = drafts.current(owner)
                    self._reply(lambda: drafts.status(owner, found) if found else {})
                case ["drafts", number]:
                    self._reply(lambda: drafts.status(owner, number))
                case ["drafts", number, "answers"]:
                    self._reply(lambda: drafts.answers(owner, number))
                case _:
                    self._answer(404, {})

        def do_POST(self) -> None:
            owner, parts = self._address()
            match parts:
                case ["drafts"]:
                    size = int(self.headers.get("Content-Length") or 0)
                    if not 0 < size <= _MAX_BYTES:
                        self._answer(400, {})
                        return
                    asked = json.loads(self.rfile.read(size))
                    questions = {q["key"]: q["messages"] for q in asked["questions"]}
                    file, known = asked["file"], asked.get("id")
                    self._reply(lambda: {"id": drafts.add(owner, questions, file, known)})
                case ["drafts", number, "again"]:
                    self._reply(lambda: drafts.again(owner, number))
                case _:
                    self._answer(404, {})

        def do_DELETE(self) -> None:
            owner, parts = self._address()
            match parts:
                case ["drafts"]:
                    self._reply(lambda: drafts.remove_all(owner))
                case ["drafts", number]:
                    self._reply(lambda: drafts.remove(owner, number))
                case _:
                    self._answer(404, {})

        def _address(self) -> tuple[str, list[str]]:
            address = urlsplit(self.path)
            owner = parse_qs(address.query).get("owner", [""])[0]
            return owner, address.path.strip("/").split("/") if owner else []

        def _reply(self, act: Callable[[], dict[str, Any] | None]) -> None:
            try:
                self._answer(200, act() or {})
            except KeyError:
                self._answer(404, {})
            except Refused:
                self._answer(409, {})
            except Full:
                self._answer(503, {})

        def _answer(self, status: int, body: dict[str, Any]) -> None:
            content = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, format: str, *args: object) -> None:
            """요청마다 남기는 기본 로그를 끈다."""

    class Server(ThreadingHTTPServer):
        daemon_threads = True

        def service_actions(self) -> None:
            """0.5초마다 불린다. 묻는 스레드가 다른 일을 하고 있어도 제때 지운다."""
            drafts.forget()

        def handle_error(self, request: object, client_address: object) -> None:
            """기본은 오류의 내용까지 적는다. 질문이 섞일 수 있어 있었다는 것만 남긴다."""
            logger.warning("요청을 처리하지 못함")

    return Server(("", port), Handler)
