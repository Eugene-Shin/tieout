"""대기열과 결과가 있는 PostgreSQL. 표는 API(api/src/main/resources/db/migration)가 만든다."""

import gzip
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import class_row
from psycopg.types.json import Jsonb

from worker.collectors.opendart import Corp

# 이 시간 동안 연장하지 않으면 워커가 죽은 것으로 보고 다른 워커가 다시 꺼낸다.
LEASE_SECONDS = 60
MAX_ATTEMPTS = 3


@dataclass(frozen=True, slots=True)
class Request:
    id: UUID
    company: str | None
    corp_code: str | None
    year: int | None
    report: str | None
    rcept_no: str | None
    with_model: bool
    verification_id: UUID | None
    attempts: int


class Store:
    """스레드마다 하나씩 쓴다."""

    def __init__(self, dsn: str) -> None:
        self._db = psycopg.connect(dsn, autocommit=True)

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *_: object) -> None:
        self._db.close()

    # ── 대기열 ────────────────────────────────────────────

    def claim(self, stage: str) -> Request | None:
        """기다리는 요청 하나를 맡는다. 맡은 워커가 죽은 요청도 다시 맡는다."""
        with self._db.transaction(), self._db.cursor(row_factory=class_row(Request)) as cursor:
            # 아래의 "다른 워커가 하고 있는지"는 한 번에 한 워커만 봐야 맞다.
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext('tieout.claim'))")
            return cursor.execute(
                """
                UPDATE request SET state = 'RUNNING', attempts = attempts + 1,
                    step = CASE stage WHEN 'CODE' THEN 'FETCH' ELSE 'MODEL' END,
                    lease_until = now() + make_interval(secs => %s)
                WHERE id = (
                    SELECT id FROM request
                    WHERE stage = %s
                      AND (state = 'QUEUED' OR state = 'RUNNING' AND lease_until < now())
                      AND (stage = 'CODE' OR (SELECT model_open FROM setting))
                      -- 한 계정의 AI 분석은 한 번에 하나만 한다.
                      AND (stage = 'CODE' OR NOT EXISTS (
                          SELECT 1 FROM request other
                          WHERE other.account_id = request.account_id AND other.stage = 'MODEL'
                            AND other.state = 'RUNNING' AND other.lease_until >= now()))
                      -- 같은 공시를 하고 있으면 끝난 뒤에 저장된 결과를 쓴다.
                      AND NOT EXISTS (
                          SELECT 1 FROM request other
                          WHERE other.stage = request.stage
                            AND other.state = 'RUNNING' AND other.lease_until >= now()
                            AND (other.rcept_no = request.rcept_no
                                 OR (other.corp_code, other.year, other.report)
                                    = (request.corp_code, request.year, request.report)))
                    ORDER BY turn, created_at
                    FOR UPDATE SKIP LOCKED LIMIT 1)
                RETURNING id, company, corp_code, year, report, rcept_no, with_model,
                    verification_id, attempts
                """,
                (LEASE_SECONDS, stage),
            ).fetchone()

    def extend(self, request: Request) -> None:
        self._update(request, "lease_until = now() + make_interval(secs => %s)", LEASE_SECONDS)

    def step(self, request: Request, step: str) -> None:
        self._update(request, "step = %s", step)

    def retry(self, request: Request) -> None:
        self._update(request, "state = 'QUEUED', lease_until = NULL")

    def wait_again(self, request: Request, *, has_moved: bool) -> None:
        """기다리던 다른 분석의 뒤로 보낸다. 받은 답이 늘었으면 시도한 수를 처음부터 센다."""
        self._update(
            request,
            "state = 'QUEUED', lease_until = NULL, turn = turn + 1, "
            "attempts = CASE WHEN %s THEN 0 ELSE attempts END",
            has_moved,
        )

    def fail(self, request: Request, message: str) -> None:
        if self._update(request, "state = 'FAILED', failure = %s, finished_at = now()", message):
            self._count_end(request, "VERIFY_FAILED")

    def finish(self, request: Request, rcept_no: str, verification: UUID) -> None:
        is_done = self._update(
            request,
            "state = 'DONE', rcept_no = %s, verification_id = %s, finished_at = now()",
            rcept_no,
            verification,
        )
        # AI 분석 차례이면 코드 검증은 hand_over에서 이미 셌다.
        if is_done and request.verification_id is None:
            self._count_end(request, "VERIFY_DONE")

    def hand_over(self, request: Request, rcept_no: str, verification: UUID) -> None:
        """코드 검증 결과를 먼저 보여 주고 모델 단계의 대기열로 넘긴다."""
        if self._update(
            request,
            "stage = 'MODEL', state = 'QUEUED', attempts = 0, lease_until = NULL, "
            "rcept_no = %s, verification_id = %s",
            rcept_no,
            verification,
        ):
            self._count_end(request, "VERIFY_DONE")

    def finish_model(
        self, request: Request, verification: UUID | None, seconds: float, failure: str | None
    ) -> None:
        """verification이 None이면 코드 검증 결과를 그대로 둔다."""
        self.spend(seconds)
        if self._update(
            request,
            "state = 'DONE', verification_id = coalesce(%s, verification_id), model_used = true, "
            "model_failure = %s, finished_at = now()",
            verification,
            failure,
        ):
            self._count_end(request, "AI_FAILED" if failure else "AI_DONE")

    def spend(self, seconds: float) -> None:
        """모델이 답하는 데 쓴 시간을 오늘의 지출에 더한다."""
        self._db.execute(
            "INSERT INTO model_usage VALUES ((now() AT TIME ZONE 'Asia/Seoul')::date, %s) "
            "ON CONFLICT (day) DO UPDATE SET seconds = model_usage.seconds + excluded.seconds",
            (seconds,),
        )

    def progress(self, request: Request, questions: int, asked: int, left: float | None) -> None:
        self._update(
            request,
            "model_questions = %s, model_asked = %s, model_seconds_left = %s",
            questions,
            asked,
            None if left is None else round(left),
        )

    def is_model_open(self) -> bool:
        """운영자가 AI 분석을 켜 두었는지."""
        row = self._db.execute("SELECT model_open FROM setting").fetchone()
        return row is not None and row[0]

    def count_questions(self, sent: int, refused: int) -> None:
        """모델 서버에 보낸 질문과, 그 가운데 답을 받지 못한 수."""
        self._count("MODEL_SENT", sent)
        self._count("MODEL_REFUSED", refused)

    def set_dart_calls(self, count: int) -> None:
        """오늘 OpenDART를 부른 수."""
        self._db.execute(
            "INSERT INTO daily_count "
            "VALUES ((now() AT TIME ZONE 'Asia/Seoul')::date, 'DART_CALL', %s) "
            "ON CONFLICT (day, name) DO UPDATE SET count = excluded.count",
            (count,),
        )

    def _count_end(self, request: Request, name: str) -> None:
        """요청이 어떻게 끝났는지 센다. 운영자가 맡긴 것은 뺀다."""
        row = self._db.execute(
            "SELECT 1 FROM request JOIN operator USING (account_id) WHERE id = %s", (request.id,)
        ).fetchone()
        if row is None:
            self._count(name, 1)

    def _count(self, name: str, added: int) -> None:
        """오늘 일어난 수를 더한다. 운영 화면의 통계에 쓴다."""
        if added == 0:
            return
        self._db.execute(
            "INSERT INTO daily_count VALUES ((now() AT TIME ZONE 'Asia/Seoul')::date, %s, %s) "
            "ON CONFLICT (day, name) DO UPDATE SET count = daily_count.count + excluded.count",
            (name, added),
        )

    def _update(self, request: Request, changes: str, *values: object) -> bool:
        # 시간을 넘겨 다른 워커가 맡은 요청은 건드리지 않는다. changes는 이 파일의 글자뿐이다.
        cursor = self._db.execute(
            f"UPDATE request SET {changes} "  # noqa: S608
            "WHERE id = %s AND state = 'RUNNING' AND attempts = %s",
            (*values, request.id, request.attempts),
        )
        return cursor.rowcount == 1

    # ── 모델의 답 ─────────────────────────────────────────

    def answers(self, rcept_no: str) -> dict[str, Any]:
        rows = self._db.execute(
            "SELECT key, reply FROM model_answer WHERE rcept_no = %s", (rcept_no,)
        )
        return dict(rows.fetchall())

    def keep_answer(self, rcept_no: str, key: str, reply: Mapping[str, Any]) -> None:
        self._db.execute(
            "INSERT INTO model_answer (rcept_no, key, reply) VALUES (%s, %s, %s) "
            "ON CONFLICT DO NOTHING",
            (rcept_no, key, Jsonb(reply)),
        )

    def delete_answers(self, days: int) -> None:
        self._db.execute(
            "DELETE FROM model_answer WHERE created_at < now() - make_interval(days => %s)",
            (days,),
        )

    # ── 결과 ──────────────────────────────────────────────

    def saved(self, rcept_no: str, engine: str, model: str | None) -> UUID | None:
        row = self._db.execute(
            "SELECT id FROM verification "
            "WHERE rcept_no = %s AND engine = %s AND model IS NOT DISTINCT FROM %s",
            (rcept_no, engine, model),
        ).fetchone()
        return row[0] if row else None

    def save(
        self,
        verification: UUID,
        rcept_no: str,
        engine: str,
        model: str | None,
        result: Mapping[str, Any],
    ) -> UUID:
        """다른 워커가 같은 공시를 먼저 저장했으면 그 결과를 쓴다."""
        counts = result["counts"]
        self._db.execute(
            "INSERT INTO verification "
            "(id, rcept_no, engine, model, issues, errors, unverifiable, result, details) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            (
                verification,
                rcept_no,
                engine,
                model,
                counts["issues"],
                counts["errors"],
                counts["unverifiable"],
                Jsonb({name: value for name, value in result.items() if name != "details"}),
                _packed(result["details"]),
            ),
        )
        saved = self.saved(rcept_no, engine, model)
        if saved is None:
            raise RuntimeError("저장한 결과를 찾을 수 없다")
        return saved

    def save_filing(self, rcept_no: str, company: str, title: str) -> None:
        self._db.execute(
            "INSERT INTO filing (rcept_no, company, title) VALUES (%s, %s, %s) "
            "ON CONFLICT (rcept_no) DO UPDATE "
            "SET company = excluded.company, title = excluded.title",
            (rcept_no, company, title),
        )

    # ── 워커가 채우는 표 ──────────────────────────────────

    def save_rules(self, rules: Sequence[Mapping[str, Any]]) -> None:
        self._db.execute(
            "INSERT INTO rule_catalog (rules) VALUES (%s) "
            "ON CONFLICT (only_row) DO UPDATE SET rules = excluded.rules, updated_at = now()",
            (Jsonb(rules),),
        )

    def replace_companies(self, corps: Iterable[Corp]) -> None:
        listed = [(corp.corp_code, corp.name, corp.stock_code) for corp in corps if corp.stock_code]
        with self._db.transaction(), self._db.cursor() as cursor:
            cursor.execute("DELETE FROM company")
            with cursor.copy("COPY company (corp_code, name, stock_code) FROM STDIN") as copy:
                for row in listed:
                    copy.write_row(row)


def _packed(details: Mapping[str, Any]) -> bytes:
    """브라우저가 받는 그대로 저장한다."""
    text = json.dumps(details, ensure_ascii=False, separators=(",", ":"))
    return gzip.compress(text.encode(), mtime=0)
