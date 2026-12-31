import gzip
import json
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest

from tests.service.test_filing import RCEPT_NO, TODAY, FakeDart, listed
from worker.collectors.opendart import Corp, DartError
from worker.service import main
from worker.service.main import Worker, check_notice, engine_digest
from worker.service.sandbox import Job, Listener, Outcome, Reason, VerificationFailed
from worker.service.store import MAX_ATTEMPTS, Store

RESULT = {
    "counts": {"issues": 2, "errors": 1, "unverifiable": 3},
    "period": "2025-01-01~2025-12-31",
    "details": {"items": [{"account": "자산"}], "cells": []},
}


class Verifier:
    def __init__(self) -> None:
        self.jobs: list[Job] = []
        self.error: Exception | None = None
        self.model_failed = False
        self.model_limited = False
        self.model_counts = (0, 0)
        self.news: list[dict[str, Any]] = []

    def __call__(self, job: Job, listen: Listener) -> Outcome:
        self.jobs.append(job)
        for news in self.news if job.model else ():
            listen(news)
        if self.error:
            raise self.error
        result = RESULT | {"model": job.model}
        seconds = 12.5 if job.model else 0
        return Outcome(
            result,
            uuid4().hex,
            "{}",
            seconds,
            self.model_failed,
            model_limited=self.model_limited,
            model_counts=self.model_counts,
        )


class Service:
    """워커와, API처럼 요청을 넣는 관리자 접속."""

    def __init__(self, dsn: str, folder: Path) -> None:
        self.admin = psycopg.connect(dsn.replace(" -c role=tieout_worker", ""), autocommit=True)
        self.store = Store(dsn)
        self.dart = FakeDart(folder, A001=[listed("사업보고서 (2025.12)")])
        self.verifier = Verifier()
        self.worker = Worker(
            self.store,
            self.dart,
            "엔진",
            "시험모델",
            verify=self.verifier,
            traces=folder / "traces",
            today=lambda: TODAY,
        )

    def add(
        self,
        *,
        with_model: bool = False,
        turn: int = 0,
        rcept_no: str | None = RCEPT_NO,
        account: UUID | None = None,
    ) -> UUID:
        number = uuid4()
        self.admin.execute(
            "INSERT INTO request "
            "(id, rcept_no, company, corp_code, year, report, with_model, turn, account_id) "
            "VALUES (%s, %s, '예시전자', '00000001', 2025, 'ANNUAL', %s, %s, %s)",
            (number, rcept_no, with_model, turn, account),
        )
        return number

    def row(self, number: UUID) -> dict[str, Any]:
        with self.admin.cursor(row_factory=psycopg.rows.dict_row) as cursor:
            row = cursor.execute(
                "SELECT r.*, v.model, v.result, v.details, f.title "
                "FROM request r LEFT JOIN verification v ON v.id = r.verification_id "
                "LEFT JOIN filing f ON f.rcept_no = r.rcept_no "
                "WHERE r.id = %s",
                (number,),
            ).fetchone()
        assert row is not None
        return row


@pytest.fixture
def service(dsn: str, tmp_path: Path) -> Iterator[Service]:
    service = Service(dsn, tmp_path)
    with service.admin, service.store:
        yield service


def test_a_request_becomes_a_saved_result(service: Service, tmp_path: Path) -> None:
    assert not service.worker.run_one("CODE")
    number = service.add()
    assert service.worker.run_one("CODE")
    row = service.row(number)
    assert (row["state"], row["title"], row["model"]) == ("DONE", "사업보고서 (2025.12)", None)
    # 수천 건의 목록은 결과와 나누어, 브라우저가 바로 푸는 gzip으로 저장한다.
    assert row["result"] == {k: v for k, v in RESULT.items() if k != "details"} | {"model": None}
    assert json.loads(gzip.decompress(row["details"])) == RESULT["details"]
    assert [p.stem for p in (tmp_path / "traces").iterdir()] == [str(row["verification_id"])]


def test_a_company_and_year_are_turned_into_a_filing(service: Service) -> None:
    number = service.add(rcept_no=None)
    service.worker.run_one("CODE")
    assert service.row(number)["rcept_no"] == RCEPT_NO


def test_the_same_filing_is_verified_once(service: Service) -> None:
    first, second = service.add(), service.add()
    service.worker.run_one("CODE")
    service.worker.run_one("CODE")
    assert len(service.verifier.jobs) == 1
    assert service.row(first)["verification_id"] == service.row(second)["verification_id"]


def test_a_bad_example_does_not_stop_the_others(service: Service) -> None:
    main.prepare_examples(service.worker, f"x,{RCEPT_NO}")
    assert [job.xbrl is not None for job in service.verifier.jobs].count(True) >= 1
    assert service.admin.execute("SELECT rcept_no FROM verification").fetchall() == [(RCEPT_NO,)]


def test_examples_are_tried_again_after_a_failure(service: Service) -> None:
    service.verifier.error = VerificationFailed(Reason.CRASHED, "멈춤")
    assert not main.prepare_examples(service.worker, RCEPT_NO)
    service.verifier.error = None
    assert main.prepare_examples(service.worker, RCEPT_NO)
    assert service.admin.execute("SELECT rcept_no FROM verification").fetchall() == [(RCEPT_NO,)]


def test_a_new_worker_waits_for_the_new_columns(service: Service) -> None:
    # 배포하면 워커가 API의 마이그레이션보다 먼저 뜰 수 있다.
    number = service.add()
    service.admin.execute("ALTER TABLE verification RENAME COLUMN details TO details_later")
    with pytest.raises(psycopg.errors.UndefinedColumn):
        main.prepare_examples(service.worker, RCEPT_NO)
    with pytest.raises(psycopg.errors.UndefinedColumn):
        service.worker.run_one("CODE")
    assert service.admin.execute("SELECT state FROM request").fetchall() == [("RUNNING",)]
    service.admin.execute("ALTER TABLE verification RENAME COLUMN details_later TO details")
    service.admin.execute("UPDATE request SET lease_until = now() - interval '1 second'")
    assert main.prepare_examples(service.worker, RCEPT_NO)
    assert service.worker.run_one("CODE")
    assert service.row(number)["state"] == "DONE"


def test_a_model_request_without_a_model_is_told_so(service: Service, tmp_path: Path) -> None:
    number = service.add(with_model=True)
    worker = Worker(
        service.store, service.dart, "엔진", None, verify=service.verifier, today=lambda: TODAY
    )
    worker.run_one("CODE")
    worker.run_one("MODEL")
    row = service.row(number)
    assert (row["state"], row["model"]) == ("DONE", None)
    assert "AI 분석이 완료되지 않았습니다" in row["model_failure"]


def test_the_day_keeps_how_many_ended_and_how(service: Service) -> None:
    def counts() -> dict[str, int]:
        return dict(service.admin.execute("SELECT name, count FROM daily_count").fetchall())

    service.add()
    service.add(with_model=True)
    service.worker.run_one("CODE")
    service.worker.run_one("CODE")
    assert counts() == {"VERIFY_DONE": 2}
    service.verifier.model_failed = service.verifier.model_limited = True
    service.worker.run_one("MODEL")
    assert counts() == {"VERIFY_DONE": 2, "AI_FAILED": 1}
    service.verifier.model_failed = False
    first, second = service.add(with_model=True), service.add(with_model=True)
    for stage in ("CODE", "CODE", "MODEL", "MODEL"):
        service.worker.run_one(stage)
    # 두 번째는 첫 번째가 저장한 결과를 쓴다.
    assert service.row(first)["verification_id"] == service.row(second)["verification_id"]
    assert counts() == {"VERIFY_DONE": 4, "AI_FAILED": 1, "AI_DONE": 1}
    service.verifier.error = VerificationFailed(Reason.UNREADABLE, "표가 없다")
    service.add(rcept_no="20260318000099")
    service.worker.run_one("CODE")
    assert counts()["VERIFY_FAILED"] == 1


def test_model_seconds_are_kept_before_the_new_permission(service: Service) -> None:
    # 배포하면 워커가 operator를 볼 권한보다 먼저 뜰 수 있다.
    number = service.add(with_model=True)
    service.worker.run_one("CODE")
    service.admin.execute("REVOKE SELECT (account_id) ON operator FROM tieout_worker")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        service.worker.run_one("MODEL")
    assert service.row(number)["state"] == "DONE"
    assert service.admin.execute("SELECT seconds FROM model_usage").fetchall() == [(12.5,)]


def test_the_day_leaves_out_what_the_operator_asked(service: Service) -> None:
    operator, member = uuid4(), uuid4()
    for account in (operator, member):
        service.admin.execute("INSERT INTO account VALUES (%s, '2020-01-01', 0, 0)", (account,))
    service.admin.execute("INSERT INTO operator (account_id) VALUES (%s)", (operator,))
    # 분석이 되면 뒤의 요청은 앞의 결과를 쓰므로 둘 다 실패시킨다.
    service.verifier.model_failed = service.verifier.model_limited = True
    for account in (operator, member):
        number = service.add(with_model=True, account=account)
        service.worker.run_one("CODE")
        service.worker.run_one("MODEL")
        assert service.row(number)["state"] == "DONE"
    counts = service.admin.execute("SELECT name, count FROM daily_count").fetchall()
    assert sorted(counts) == [("AI_FAILED", 1), ("VERIFY_DONE", 1)]


def test_an_example_is_verified_without_a_request(service: Service) -> None:
    service.worker.prepare(RCEPT_NO)
    service.worker.prepare(RCEPT_NO)
    assert len(service.verifier.jobs) == 1
    assert service.admin.execute("SELECT rcept_no FROM verification").fetchall() == [(RCEPT_NO,)]


def test_the_code_result_is_shown_before_the_model_answers(service: Service) -> None:
    number = service.add(with_model=True)
    service.worker.run_one("CODE")
    row = service.row(number)
    assert (row["stage"], row["state"], row["model"]) == ("MODEL", "QUEUED", None)
    assert row["verification_id"] is not None
    service.worker.run_one("MODEL")
    row = service.row(number)
    assert (row["state"], row["model"], row["model_used"]) == ("DONE", "시험모델", True)
    assert service.admin.execute("SELECT seconds FROM model_usage").fetchall() == [(12.5,)]
    # 저장된 모델 결과를 다시 쓰면 모델을 부르지 않는다.
    again = service.add(with_model=True)
    service.worker.run_one("CODE")
    row = service.row(again)
    assert (row["state"], row["model"], row["model_used"]) == ("DONE", "시험모델", False)


def test_a_failed_model_keeps_the_code_result(service: Service) -> None:
    number = service.add(with_model=True)
    service.worker.run_one("CODE")
    service.verifier.model_failed = True
    for _ in range(MAX_ATTEMPTS):
        service.worker.run_one("MODEL")
    row = service.row(number)
    assert (row["state"], row["model"]) == ("DONE", None)
    assert "규칙과 계산으로 검증한 결과" in row["model_failure"]


def test_a_daily_limit_of_the_model_server_is_explained(service: Service) -> None:
    number = service.add(with_model=True)
    service.worker.run_one("CODE")
    service.verifier.model_failed = service.verifier.model_limited = True
    service.worker.run_one("MODEL")
    row = service.row(number)
    assert (row["state"], row["model"]) == ("DONE", None)
    # 코드로 검증한 결과는 그대로 보인다.
    assert row["verification_id"] is not None
    assert "하루 사용량" in row["model_failure"]


def test_a_stopped_analysis_goes_on_from_the_kept_answers(service: Service) -> None:
    number = service.add(with_model=True)
    service.worker.run_one("CODE")
    reply = {"content": "답", "finished": True, "model": "m", "usage": {}, "seconds": 1.0}
    service.verifier.news = [
        {"questions": 4},
        {"asked": 1, "key": "가", "reply": reply},
        {"asked": 2, "key": "나", "reply": reply},
    ]
    service.verifier.model_failed = True
    service.worker.run_one("MODEL")
    row = service.row(number)
    assert (row["state"], row["model_questions"], row["model_asked"]) == ("QUEUED", 4, 2)
    assert row["model_seconds_left"] is not None
    service.verifier.model_failed = False
    service.worker.run_one("MODEL")
    assert service.verifier.jobs[-1].answers == {"가": reply, "나": reply}
    row = service.row(number)
    assert (row["state"], row["model"], row["model_failure"]) == ("DONE", "시험모델", None)
    spent = service.admin.execute("SELECT seconds FROM model_usage").fetchone()
    assert spent == (25.0,)


def test_a_long_analysis_lets_the_others_go_first(service: Service) -> None:
    long, short = (
        service.add(with_model=True),
        service.add(with_model=True, rcept_no="20260320000002"),
    )
    service.worker.run_one("CODE")
    service.worker.run_one("CODE")
    service.verifier.model_failed = True
    service.worker.run_one("MODEL")
    service.verifier.model_failed = False
    service.worker.run_one("MODEL")
    assert (service.row(long)["state"], service.row(short)["state"]) == ("QUEUED", "DONE")


def test_an_analysis_that_never_ends_is_given_up(service: Service) -> None:
    number = service.add(with_model=True)
    service.worker.run_one("CODE")
    service.verifier.model_failed = True
    for _ in range(MAX_ATTEMPTS):
        service.worker.run_one("MODEL")
    row = service.row(number)
    assert (row["state"], row["model"]) == ("DONE", None)
    assert "남은 분석부터" in row["model_failure"]


def test_old_answers_are_deleted(service: Service) -> None:
    service.store.keep_answer(RCEPT_NO, "가", {})
    service.store.keep_answer(RCEPT_NO, "나", {})
    service.admin.execute(
        "UPDATE model_answer SET created_at = now() - interval '31 days' WHERE key = '가'"
    )
    service.store.delete_answers(30)
    assert service.store.answers(RCEPT_NO) == {"나": {}}


def test_an_external_model_needs_the_name_shown_to_users(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TIEOUT_MODEL_PROVIDER", raising=False)
    check_notice(None)
    check_notice("local")
    with pytest.raises(ValueError, match="TIEOUT_MODEL_PROVIDER"):
        check_notice("gemma-4-26b-a4b-gemini")
    monkeypatch.setenv("TIEOUT_MODEL_PROVIDER", "Google")
    check_notice("gemma-4-26b-a4b-gemini")
    monkeypatch.setenv("TIEOUT_DRAFT_ANALYSIS", "true")
    check_notice("gemma-4-26b-a4b-gemini")
    monkeypatch.setenv("TIEOUT_MODEL_PROVIDER", "다른 회사")
    with pytest.raises(ValueError, match="Google"):
        check_notice("gemma-4-26b-a4b-gemini")


def test_a_failure_is_shown_without_internal_details(service: Service) -> None:
    service.verifier.error = VerificationFailed(Reason.UNREADABLE, "XbrlFormatError")
    unreadable = service.add()
    service.worker.run_one("CODE")
    assert service.row(unreadable)["failure"] == "원본 파일의 재무제표를 읽지 못했습니다."
    service.verifier.error = RuntimeError("비밀")
    broken = service.add()
    service.worker.run_one("CODE")
    row = service.row(broken)
    assert row["state"] == "FAILED"
    assert "비밀" not in row["failure"]


def test_a_silent_server_is_tried_again_a_few_times(service: Service) -> None:
    service.dart.error = DartError("연결", "")
    number = service.add()
    for _ in range(MAX_ATTEMPTS - 1):
        service.worker.run_one("CODE")
        assert service.row(number)["state"] == "QUEUED"
    service.worker.run_one("CODE")
    assert "잠시 뒤" in service.row(number)["failure"]


def test_a_request_of_a_dead_worker_is_taken_over(service: Service) -> None:
    number = service.add()
    dead = service.store.claim("CODE")
    assert dead is not None
    assert service.store.claim("CODE") is None
    service.admin.execute("UPDATE request SET lease_until = now() - interval '1 second'")
    taken = service.store.claim("CODE")
    assert taken is not None
    assert taken.id == number
    # 늦게 깨어난 워커는 상태를 바꾸지 못한다.
    service.store.fail(dead, "늦음")
    assert service.row(number)["state"] == "RUNNING"
    service.store.fail(replace(taken), "실패")
    assert service.row(number)["state"] == "FAILED"


def test_a_person_with_many_requests_does_not_block_others(service: Service) -> None:
    service.add(turn=0)
    many = service.add(turn=1)
    other = service.add(turn=0)
    service.worker.run_one("CODE")
    service.worker.run_one("CODE")
    assert service.row(other)["state"] == "DONE"
    assert service.row(many)["state"] == "QUEUED"


def test_one_account_uses_the_model_once_at_a_time(service: Service) -> None:
    accounts = [uuid4(), uuid4()]
    for account in accounts:
        service.admin.execute("INSERT INTO account VALUES (%s, now(), 0, 0)", (account,))
    mine = [
        service.add(with_model=True, account=accounts[0], rcept_no=f"2026039900000{number}")
        for number in range(2)
    ]
    theirs = service.add(with_model=True, account=accounts[1], rcept_no="20260399000002")
    service.admin.execute("UPDATE request SET stage = 'MODEL', corp_code = NULL")
    claimed = [service.store.claim("MODEL") for _ in range(3)]
    assert [request and request.id for request in claimed] == [mine[0], theirs, None]
    first = claimed[0]
    assert first is not None
    service.store.finish_model(first, None, 1, None)
    second = service.store.claim("MODEL")
    assert second is not None
    assert second.id == mine[1]


def test_the_same_filing_is_not_verified_twice_at_the_same_time(service: Service) -> None:
    first, second = service.add(), service.add()
    same_company = [service.add(rcept_no=None, turn=1) for _ in range(2)]
    other = service.add(rcept_no="20260399999999", turn=2)
    # 회사와 연도로 찾는 두 요청은 앞의 것과 다른 회사다.
    service.admin.execute(
        "UPDATE request SET corp_code = '00000002' WHERE id = ANY(%s)", (same_company,)
    )
    service.admin.execute("UPDATE request SET corp_code = NULL WHERE id = %s", (other,))
    claimed = [service.store.claim("CODE") for _ in range(4)]
    assert [request and request.id for request in claimed] == [first, same_company[0], other, None]
    assert claimed[0] is not None
    service.store.fail(claimed[0], "실패")
    again = service.store.claim("CODE")
    assert again is not None
    assert again.id == second


def test_many_workers_never_take_the_same_request(service: Service, dsn: str) -> None:
    accounts = [uuid4() for _ in range(5)]
    for account in accounts:
        service.admin.execute("INSERT INTO account VALUES (%s, now(), 0, 0)", (account,))
    for number in range(40):
        service.add(rcept_no=f"{20260399000000 + number}", account=accounts[number % 5])
    service.admin.execute("UPDATE request SET corp_code = NULL")

    def take_all(stage: str) -> list[UUID]:
        with Store(dsn) as store:
            start.wait()
            taken = []
            while request := store.claim(stage):
                taken.append(request.id)
            return taken

    for stage, expected in (("CODE", 40), ("MODEL", 5)):
        # 모델 단계는 계정마다 하나씩만 나간다.
        service.admin.execute("UPDATE request SET stage = %s, state = 'QUEUED'", (stage,))
        start = threading.Barrier(8)
        with ThreadPoolExecutor(8) as pool:
            taken = [n for part in pool.map(take_all, [stage] * 8) for n in part]
        assert len(taken) == len(set(taken)) == expected


def test_gpu_time_is_counted_when_the_model_stage_dies(service: Service) -> None:
    service.add(with_model=True)
    service.worker.run_one("CODE")
    service.verifier.error = VerificationFailed(Reason.CRASHED, "시간 초과", 3600)
    service.worker.run_one("MODEL")
    assert service.admin.execute("SELECT seconds FROM model_usage").fetchall() == [(3600,)]


def test_a_thread_starts_again_after_any_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "_RECONNECT_SECONDS", 0)
    stop, runs = threading.Event(), []

    def job() -> None:
        runs.append(1)
        if len(runs) == 3:
            stop.set()
        raise OSError

    main._keep_running(job, stop)
    assert len(runs) == 3


def test_the_worker_fills_companies_and_rules(service: Service) -> None:
    listed_company = Corp("00000001", "예시전자", "000001", "20260101")
    service.store.replace_companies([listed_company])
    service.store.replace_companies([listed_company, Corp("00000002", "비상장", None, "20260101")])
    assert service.admin.execute("SELECT name FROM company").fetchall() == [("예시전자",)]
    service.store.save_rules([{"id": "a"}])
    service.store.save_rules([{"id": "b"}])
    assert service.admin.execute("SELECT rules FROM rule_catalog").fetchall() == [([{"id": "b"}],)]


def test_the_engine_changes_with_a_rule(tmp_path: Path) -> None:
    for name in ("rules/a.yaml", "worker/summary.py", "worker/service/result.py"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("1")
    before = engine_digest(tmp_path)
    assert engine_digest(tmp_path) == before
    # 무엇을 묻는지 바꿔도 저장된 결과를 다시 쓰지 않는다.
    assert engine_digest(tmp_path, settings="100,True") != engine_digest(tmp_path, "100,False")
    (tmp_path / "rules/a.yaml").write_text("2")
    assert engine_digest(tmp_path) != before


def test_analyses_wait_while_the_operator_has_turned_them_off(service: Service) -> None:
    number = service.add(with_model=True)
    service.admin.execute("UPDATE setting SET model_open = false")
    assert service.worker.run_one("CODE")
    assert not service.store.is_model_open()
    assert not service.worker.run_one("MODEL")
    assert service.row(number)["state"] == "QUEUED"
    service.admin.execute("UPDATE setting SET model_open = true")
    assert service.worker.run_one("MODEL")
    assert service.row(number)["state"] == "DONE"


def test_calls_to_other_servers_are_counted(service: Service) -> None:
    service.verifier.model_counts = (9, 4)
    service.add(with_model=True)
    service.worker.run_one("CODE")
    service.worker.run_one("MODEL")
    service.store.set_dart_calls(5)
    service.store.set_dart_calls(7)
    counts: dict[str, int] = dict(
        service.admin.execute("SELECT name, count FROM daily_count").fetchall()
    )
    assert (counts["MODEL_SENT"], counts["MODEL_REFUSED"], counts["DART_CALL"]) == (9, 4, 7)
