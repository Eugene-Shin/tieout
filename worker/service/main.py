"""대기열에서 검증 요청을 꺼내 처리하는 워커. `python -m worker.service.main`으로 띄운다.

코드 검증과 모델 단계를 다른 스레드가 맡는다. GPU가 늦게 켜져도 코드 검증이 밀리지 않는다.
"""

import hashlib
import logging
import os
import signal
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from datetime import UTC, date, datetime
from functools import partial
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg

from worker.collectors.opendart import KST, DartError, OpenDartClient
from worker.harness.model import load_endpoints
from worker.harness.pipeline import ROOT
from worker.service import sandbox
from worker.service.catalog import to_catalog
from worker.service.counted import CountedPace
from worker.service.draft import Drafts, asker_of
from worker.service.draft import serve as serve_drafts
from worker.service.filing import Dart, FetchFailed, fetch, find, open_reports
from worker.service.sandbox import Job, Listener, Outcome, Reason, VerificationFailed
from worker.service.store import LEASE_SECONDS, MAX_ATTEMPTS, Request, Store
from worker.service.verify_once import ASK_NOTES, AT_ONCE, MOST_QUESTIONS, TOKENS_PER_MINUTE
from worker.verifier.rule import load_rules

logger = logging.getLogger("worker.service")

_POLL_SECONDS = 1.0
_RECONNECT_SECONDS = 5.0
_REPORT_SECONDS = 60.0
_DAY = 24 * 3600.0
_KEPT_DAYS = 7
# 배포하면 API의 마이그레이션보다 먼저 떠서 새 표나 권한이 아직 없을 수 있다. 잠시 뒤 다시 한다.
_DB_NOT_READY = (
    psycopg.OperationalError,
    psycopg.errors.UndefinedColumn,
    psycopg.errors.UndefinedTable,
    psycopg.errors.InsufficientPrivilege,
)
_CRASHED = "검증을 끝내지 못했습니다. 잠시 뒤 다시 시도해 주세요."
_UNREADABLE = "원본 파일의 재무제표를 읽지 못했습니다."
_MODEL_FAILED = "AI 분석이 완료되지 않았습니다. 현재는 규칙과 계산으로 검증한 결과만 표시됩니다."
_MODEL_STOPPED = (
    "AI 분석이 완료되지 않았습니다. 다시 실행하면 남은 분석부터 진행합니다. "
    "현재는 규칙과 계산으로 검증한 결과만 표시됩니다."
)
_MODEL_LIMITED = (
    "하루 사용량이 모두 차서 AI 분석이 완료되지 않았습니다. 내일 다시 실행하면 남은 분석부터 "
    "진행합니다. 현재는 규칙과 계산으로 검증한 결과만 표시됩니다."
)
# 받은 답을 두는 기간.
_ANSWER_DAYS = 30


class Worker:
    """요청 하나를 처리한다."""

    def __init__(
        self,
        store: Store,
        dart: Dart,
        engine: str,
        model: str | None,
        *,
        verify: Callable[[Job, Listener], Outcome] = sandbox.verify,
        traces: Path | None = None,
        today: Callable[[], date] = lambda: datetime.now(UTC).astimezone(KST).date(),
    ) -> None:
        self._store = store
        self._dart = dart
        self._engine = engine
        self._model = model
        self._verify = verify
        self._traces = traces
        self._today = today

    def run_one(self, stage: str) -> bool:
        """기다리는 요청이 없으면 False."""
        request = self._store.claim(stage)
        if request is None:
            return False
        handle = self._code if stage == "CODE" else self._ask_model
        try:
            if request.attempts > MAX_ATTEMPTS:
                raise VerificationFailed(Reason.CRASHED, "여러 번 멈춤")
            with self._extending(request):
                handle(request)
        except _DB_NOT_READY:
            raise
        except FetchFailed as error:
            if error.again and request.attempts < MAX_ATTEMPTS:
                self._store.retry(request)
            else:
                self._give_up(stage, request, str(error))
        except VerificationFailed as error:
            logger.warning("%s %s: %s", request.id, stage, error)
            message = _UNREADABLE if error.reason is Reason.UNREADABLE else _CRASHED
            self._give_up(stage, request, message, error.model_seconds)
        except Exception as error:
            # 원래 메시지에는 공시의 내용이나 요청 주소가 섞일 수 있어 종류만 남긴다.
            logger.error("%s %s: %s", request.id, stage, type(error).__name__)
            self._give_up(stage, request, _CRASHED)
        return True

    @contextmanager
    def _extending(self, request: Request) -> Iterator[None]:
        """오래 걸려도 다른 워커가 가져가지 않게 맡은 시간을 늘린다."""
        done = threading.Event()

        def extend() -> None:
            while not done.wait(LEASE_SECONDS / 3):
                self._store.extend(request)

        thread = threading.Thread(target=extend, daemon=True)
        thread.start()
        try:
            yield
        finally:
            done.set()
            thread.join()

    def _give_up(
        self, stage: str, request: Request, message: str, model_seconds: float = 0
    ) -> None:
        if stage == "CODE":
            self._store.fail(request, message)
        else:
            self._store.finish_model(request, None, model_seconds, _MODEL_STOPPED)

    def _code(self, request: Request) -> None:
        rcept_no, title = request.rcept_no, None
        if rcept_no is None:
            if request.corp_code is None or request.year is None or request.report is None:
                raise ValueError("찾을 공시를 알 수 없다")
            filing = find(
                self._dart, request.corp_code, request.year, request.report, self._today()
            )
            rcept_no, title = filing.rcept_no, filing.report_name
        model = self._model if request.with_model else None
        if model and (done := self._store.saved(rcept_no, self._engine, model)):
            self._store.finish(request, rcept_no, done)
            return
        verification = self._verified(rcept_no, title, lambda: self._store.step(request, "VERIFY"))
        if request.with_model:
            # 모델이 없어도 넘긴다. 모델 단계가 AI 분석을 하지 못했다고 알리고 끝낸다.
            self._store.hand_over(request, rcept_no, verification)
        else:
            self._store.finish(request, rcept_no, verification)

    def prepare(self, rcept_no: str) -> None:
        """첫 화면의 예시처럼 요청이 없어도 결과가 있어야 하는 공시를 검증해 둔다."""
        self._verified(rcept_no, None, lambda: None)

    def _verified(self, rcept_no: str, title: str | None, fetched_all: Callable[[], None]) -> UUID:
        """저장된 코드 검증 결과. 없으면 받아서 검증한다."""
        if saved := self._store.saved(rcept_no, self._engine, None):
            return saved
        fetched = fetch(self._dart, rcept_no, title)
        fetched_all()
        outcome = self._verify(Job(fetched.xbrl, fetched.body), lambda _: None)
        title = fetched.title
        if "(" not in title and (period := outcome.result["period"]):
            ended = date.fromisoformat(period.rpartition("~")[2])
            title = f"{title} ({ended:%Y.%m})"
        self._store.save_filing(rcept_no, fetched.company, title)
        return self._save(rcept_no, None, outcome)

    def _ask_model(self, request: Request) -> None:
        if request.rcept_no is None:
            raise ValueError("모델 단계를 할 수 없다")
        if self._model is None:
            # 추론 서버를 끄고 다시 띄우면 그 전에 받은 요청이 남아 있을 수 있다.
            self._store.finish_model(request, None, 0, _MODEL_FAILED)
            return
        if done := self._store.saved(request.rcept_no, self._engine, self._model):
            self._store.finish(request, request.rcept_no, done)
            return
        # 코드 검증에서 받아 둔 파일을 다시 쓴다.
        fetched = fetch(self._dart, request.rcept_no)
        answers = self._store.answers(request.rcept_no)
        job = Job(fetched.xbrl, fetched.body, self._model, answers)
        outcome = self._verify(job, self._listener(request, request.rcept_no))
        self._store.count_questions(*outcome.model_counts)
        has_moved = len(self._store.answers(request.rcept_no)) > len(answers)
        is_waiting = outcome.model_failed and not outcome.model_limited
        if is_waiting and (has_moved or request.attempts < MAX_ATTEMPTS):
            # 시간이 되었거나 서버가 붐빈다. 다음 차례에 받아 둔 답 다음부터 이어서 묻는다.
            self._store.spend(outcome.model_seconds)
            self._store.wait_again(request, has_moved=has_moved)
            return
        if outcome.model_failed:
            # 일부만 물은 결과를 저장하면 다음 사람도 그 결과를 보게 된다.
            message = _MODEL_LIMITED if outcome.model_limited else _MODEL_STOPPED
            self._store.finish_model(request, None, outcome.model_seconds, message)
            return
        saved = self._save(request.rcept_no, self._model, outcome)
        self._store.finish_model(request, saved, outcome.model_seconds, None)

    def _listener(self, request: Request, rcept_no: str) -> Listener:
        """받은 답을 바로 저장하고, 남은 질문과 시간을 화면에 알린다."""
        questions = received = 0
        started = time.monotonic()

        def listen(news: Mapping[str, Any]) -> None:
            nonlocal questions, received
            if "questions" in news:
                questions = news["questions"]
                self._store.progress(request, questions, 0, None)
                return
            received += 1
            self._store.keep_answer(rcept_no, news["key"], news["reply"])
            asked = min(news["asked"], questions)
            left = (time.monotonic() - started) / received * (questions - asked)
            self._store.progress(request, questions, asked, left)

        return listen

    def _save(self, rcept_no: str, model: str | None, outcome: Outcome) -> UUID:
        # 결과의 id가 곧 기록 파일의 이름이다.
        if self._traces:
            self._traces.mkdir(parents=True, exist_ok=True)
            (self._traces / f"{UUID(outcome.trace_id)}.json").write_text(
                outcome.trace, encoding="utf-8"
            )
        return self._store.save(
            UUID(outcome.trace_id), rcept_no, self._engine, model, outcome.result
        )


def engine_digest(root: Path = ROOT, settings: str = "") -> str:
    """규칙, 택사노미, 검증 코드가 하나라도 바뀌면 달라지는 값. 바뀌면 저장된 결과를 쓰지 않는다."""
    digest = hashlib.sha256(settings.encode())
    worker = root / "worker"
    paths = [worker / "summary.py", worker / "service" / "result.py"]
    folders = [worker / name for name in ("parsing", "normalize", "verifier", "harness")]
    for folder in (root / "rules", root / "taxonomies", *folders):
        paths += [p for p in folder.rglob("*") if p.suffix in (".py", ".yaml", ".json")]
    for path in sorted(paths):
        digest.update(str(path.relative_to(root)).encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()[:16]


def check_notice(model: str | None) -> None:
    """공시 내용이 외부로 나가는데 화면에 알리지 않는 일이 없게 한다."""
    if not model or not load_endpoints()[model].external:
        return
    provider = os.environ.get("TIEOUT_MODEL_PROVIDER")
    if not provider:
        raise ValueError(f"{model}은 외부 서버다. TIEOUT_MODEL_PROVIDER에 받는 회사를 적는다")
    if os.environ.get("TIEOUT_DRAFT_ANALYSIS") == "true" and provider != "Google":
        # 동의 화면(ConsentDialog.tsx)에 받는 회사를 적었다. 문구부터 바꾸고 다시 동의받는다.
        raise ValueError("공시 전 파일의 동의 문구는 Google로 보낼 때만 맞다")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # 비어 있으면 PGHOST 같은 PostgreSQL의 환경 변수를 쓴다.
    dsn = os.environ.get("TIEOUT_DB_DSN", "")
    cache = Path(os.environ["TIEOUT_CACHE_DIR"])
    traces = Path(folder) if (folder := os.environ.get("TIEOUT_TRACE_DIR")) else None
    model = os.environ.get("TIEOUT_MODEL") or None
    dart = OpenDartClient(os.environ["OPENDART_API_KEY"], cache)
    # 무엇을 얼마나 묻는지가 달라지면 결과도 달라진다.
    engine = engine_digest(settings=f"{MOST_QUESTIONS},{ASK_NOTES}")
    check_notice(model)
    open_reports()  # 설정이 틀렸으면 요청을 받기 전에 멈춘다.
    drafts = Drafts()
    opened = model is not None and os.environ.get("TIEOUT_DRAFT_ANALYSIS") == "true"
    if opened:
        threading.Thread(target=serve_drafts(drafts).serve_forever, daemon=True).start()
    stop = threading.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stop.set())

    def serve(stage: str) -> None:
        with Store(dsn) as store:
            worker = Worker(store, dart, engine, model, traces=traces)
            while not stop.is_set():
                if not worker.run_one(stage):
                    stop.wait(_POLL_SECONDS)

    def serve_model() -> None:
        """공시 전 파일의 질문도 이 스레드에서 번갈아 묻는다. 그래야 분당 한도를 함께 지킨다."""
        pace = CountedPace(TOKENS_PER_MINUTE)
        asker = asker_of(model, drafts.is_wanted, pace) if opened and model else None
        with Store(dsn) as store:
            worker = Worker(store, dart, engine, model, traces=traces)
            while not stop.is_set():
                can_ask = asker is not None and store.is_model_open()
                spent = drafts.run_one(asker, AT_ONCE) if asker and can_ask else None
                if spent:
                    store.spend(spent)
                if spent is not None:
                    store.count_questions(*pace.take())
                    pace.rest()
                if not worker.run_one("MODEL") and spent is None:
                    stop.wait(_POLL_SECONDS)

    def refresh() -> None:
        with Store(dsn) as store:
            store.save_rules(to_catalog(load_rules(ROOT)))
            worker = Worker(store, dart, engine, model, traces=traces)
            while not stop.is_set():
                is_ready = prepare_examples(worker, os.environ.get("TIEOUT_EXAMPLES", ""))
                try:
                    store.replace_companies(dart.corp_codes())
                    wait = _DAY if is_ready else _DAY / 24
                except DartError as error:
                    logger.warning("회사 목록을 받지 못함: %s", error)
                    wait = _DAY / 24
                store.delete_answers(_ANSWER_DAYS)
                delete_old(cache, time.time() - _KEPT_DAYS * _DAY)
                stop.wait(wait)

    def report_calls() -> None:
        """운영 화면이 볼 수 있게 OpenDART를 부른 수를 DB에도 적는다."""
        with Store(dsn) as store:
            while not stop.is_set():
                store.set_dart_calls(dart.calls_today())
                stop.wait(_REPORT_SECONDS)

    stages = ["CODE"] * int(os.environ.get("TIEOUT_CODE_WORKERS", "2"))
    jobs = [*(partial(serve, stage) for stage in stages), serve_model]
    threads = [
        threading.Thread(target=_keep_running, args=(job, stop))
        for job in (*jobs, refresh, report_calls)
    ]
    for thread in threads:
        thread.start()
    logger.info("워커 시작: 엔진 %s, 모델 %s", engine, model or "없음")
    for thread in threads:
        thread.join()
    return 0


def prepare_examples(worker: Worker, listed: str) -> bool:
    """예시를 하나 준비하지 못해도 나머지는 준비한다. 모두 준비했으면 True."""
    is_ready = True
    for rcept_no in listed.replace(",", " ").split():
        try:
            worker.prepare(rcept_no)
        except _DB_NOT_READY:
            raise
        except (FetchFailed, VerificationFailed) as error:
            logger.warning("예시 %s를 검증하지 못함: %s", rcept_no, error)
            is_ready = False
        except Exception as error:
            logger.warning("예시 %s를 검증하지 못함: %s", rcept_no, type(error).__name__)
            is_ready = False
    return is_ready


def _keep_running(job: Callable[[], None], stop: threading.Event) -> None:
    """DB 연결이 끊기거나 뜻밖의 오류가 나면 다시 시작한다."""
    while not stop.is_set():
        try:
            job()
        except Exception as error:
            # 잡지 않으면 이 스레드만 조용히 사라진다. 메시지에는 접속 정보가 섞일 수 있다.
            logger.warning("멈춰서 다시 시작: %s", type(error).__name__)
            stop.wait(_RECONNECT_SECONDS)


def delete_old(cache: Path, before: float) -> None:
    """받아 둔 공시 원본을 오래되면 지운다. 다시 필요하면 다시 받는다."""
    for path in cache.rglob("*"):
        # 보는 사이에 다른 스레드가 쓰던 임시 파일이 없어질 수 있다.
        with suppress(FileNotFoundError):
            if path.is_file() and path.stat().st_mtime < before:
                path.unlink()


if __name__ == "__main__":
    sys.exit(main())
