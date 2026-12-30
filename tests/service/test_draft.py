import json
import logging
import threading
from collections.abc import Callable, Iterator
from http.client import HTTPConnection
from typing import Any

import httpx
import pytest

from worker.harness.model import (
    ChatModel,
    DailyLimitError,
    ModelError,
    Reply,
    load_endpoints,
)
from worker.service import draft
from worker.service.draft import Drafts, Refused, State, serve

QUESTIONS = {name: [{"role": "user", "content": f"비밀 {name}"}] for name in ("가", "나", "다")}


class Server:
    def __init__(self) -> None:
        self.asked: list[str] = []
        self.error: Exception | None = None
        self.then: Callable[[], object] = lambda: None
        self.reply = Reply("답", True, "m", {}, 2.0)

    def ask(self, messages: list[dict[str, str]]) -> Reply:
        self.asked.append(messages[0]["content"])
        if self.error:
            raise self.error
        self.then()
        return self.reply


class Clock:
    now = 0.0

    def pass_by(self, seconds: float) -> None:
        self.now += seconds

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def drafts(clock: Clock) -> Drafts:
    return Drafts(clock)


def test_every_question_is_asked_and_the_answers_are_given_back(
    drafts: Drafts, clock: Clock
) -> None:
    server = Server()
    server.then = lambda: clock.pass_by(server.reply.seconds)
    assert drafts.run_one(server) is None
    number = drafts.add("나", QUESTIONS, "f")
    assert drafts.status("나", number)["state"] == State.WAITING
    with pytest.raises(KeyError):
        drafts.answers("나", number)
    assert drafts.run_one(server) == 6.0
    status = drafts.status("나", number)
    assert (status["state"], status["asked"], status["questions"]) == (State.ANSWERED, 3, 3)
    assert set(drafts.answers("나", number)) == set(QUESTIONS)
    # 되물을 것이 생기면 받은 답을 두고 새로 생긴 것만 묻는다.
    drafts.add("나", {"라": QUESTIONS["가"]}, "f", number)
    drafts.run_one(server)
    assert len(server.asked) == 4
    assert len(drafts.answers("나", number)) == 4
    with pytest.raises(KeyError):
        drafts.add("나", {str(n): QUESTIONS["가"] for n in range(1000)}, "f", number)
    drafts.remove("나", number)
    with pytest.raises(KeyError):
        drafts.status("나", number)


def test_another_account_sees_nothing(drafts: Drafts) -> None:
    number = drafts.add("나", QUESTIONS, "f")
    drafts.run_one(Server())
    for act in (drafts.status, drafts.answers, drafts.again, drafts.remove):
        with pytest.raises(KeyError):
            act("남", number)
    with pytest.raises(KeyError):
        drafts.add("남", {}, "f", number)
    # 같은 파일을 가진 사람에게도 없는 것과 같다.
    assert drafts.current("남") is None
    drafts.remove_all("남")
    assert drafts.current("나") == number
    assert drafts.status("나", number)["state"] == State.ANSWERED
    drafts.remove_all("나")
    assert drafts.current("나") is None


def test_an_unfinished_answer_is_asked_again(drafts: Drafts, clock: Clock) -> None:
    server = Server()
    server.then = lambda: clock.pass_by(server.reply.seconds)
    server.reply = Reply("", False, "m", {}, 1.0)
    number = drafts.add("나", {"가": QUESTIONS["가"]}, "f")
    assert drafts.run_one(server) == 3.0
    assert len(server.asked) == 3
    assert drafts.status("나", number)["state"] == State.ANSWERED


def test_answers_can_be_taken_only_so_many_times(drafts: Drafts) -> None:
    number = drafts.add("나", QUESTIONS, "f")
    drafts.run_one(Server())
    for _ in range(20):
        drafts.answers("나", number)
    with pytest.raises(KeyError):
        drafts.answers("나", number)
    assert drafts.current("나") is None


def test_one_account_has_one_analysis_at_a_time(drafts: Drafts) -> None:
    drafts.add("나", QUESTIONS, "f")
    with pytest.raises(Refused):
        drafts.add("나", QUESTIONS, "f")
    second = drafts.add("남", QUESTIONS, "f")
    assert drafts.status("남", second)["ahead"] == 1


def test_nothing_more_is_sent_after_it_is_stopped_or_too_old(drafts: Drafts, clock: Clock) -> None:
    server = Server()
    number = drafts.add("나", QUESTIONS, "f")
    server.then = lambda: drafts.remove("나", number)
    drafts.run_one(server)
    assert server.asked == ["비밀 가"]
    server.then = lambda: None
    number = drafts.add("나", QUESTIONS, "f")
    clock.now = draft.KEPT_SECONDS + 1
    assert drafts.run_one(server) is None
    with pytest.raises(KeyError):
        drafts.status("나", number)


def test_a_finished_analysis_is_kept_for_an_hour(drafts: Drafts, clock: Clock) -> None:
    server = Server()
    number = drafts.add("나", QUESTIONS, "f")
    clock.now = 10_000.0
    drafts.run_one(server)
    clock.now += draft.KEPT_AFTER_SECONDS - 1
    assert drafts.status("나", number)["keptSeconds"] == 1
    clock.now += 2
    drafts.forget()
    assert drafts.current("나") is None
    server.error = DailyLimitError("x")
    drafts.add("나", QUESTIONS, "f")
    drafts.run_one(server)
    clock.now += draft.KEPT_AFTER_SECONDS + 1
    assert drafts.current("나") is None


def test_a_busy_server_is_not_asked_again_once_it_is_stopped(drafts: Drafts) -> None:
    sent: list[httpx.Request] = []

    def busy(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        drafts.remove("나", number)
        return httpx.Response(503)

    endpoint = load_endpoints()["gemma-4-26b-a4b-gemini"].model_copy(update={"key_env": None})
    http = httpx.Client(transport=httpx.MockTransport(busy))
    model = ChatModel(endpoint, http, lambda _: None, drafts.is_wanted)
    number = drafts.add("나", QUESTIONS, "f")
    drafts.run_one(model)
    assert len(sent) == 1


def test_questions_go_out_together(drafts: Drafts) -> None:
    together = threading.Barrier(3, timeout=10)
    server = Server()
    server.then = together.wait
    number = drafts.add("나", QUESTIONS, "f")
    # 겹친 시간은 한 번만 센다.
    assert drafts.run_one(server, at_once=3) == 2
    assert sorted(server.asked) == ["비밀 가", "비밀 나", "비밀 다"]
    assert drafts.answers("나", number).keys() == QUESTIONS.keys()


def test_stopping_holds_back_every_waiting_question(drafts: Drafts) -> None:
    together = threading.Barrier(2, timeout=10)
    server = Server()
    questions = {str(n): [{"role": "user", "content": str(n)}] for n in range(9)}
    number = drafts.add("나", questions, "f")

    def stop() -> None:
        if together.wait() == 0:
            drafts.remove("나", number)
        together.wait()

    server.then = stop
    drafts.run_one(server, at_once=2)
    assert len(server.asked) == 2
    assert drafts.current("나") is None


def test_failures_at_once_count_as_one(drafts: Drafts) -> None:
    together = threading.Barrier(3, timeout=10)
    server = Server()

    def fail() -> None:
        together.wait()
        raise ModelError("HTTP 503")

    server.then = fail
    number = drafts.add("나", QUESTIONS, "f")
    drafts.run_one(server, at_once=3)
    assert (len(server.asked), drafts.status("나", number)["state"]) == (3, State.WAITING)


def test_a_busy_server_is_tried_again_and_then_explained(drafts: Drafts) -> None:
    server = Server()
    number = drafts.add("나", QUESTIONS, "f")
    server.error = ModelError("HTTP 503")
    drafts.run_one(server)
    drafts.run_one(server)
    assert drafts.status("나", number)["state"] == State.WAITING
    drafts.run_one(server)
    status = drafts.status("나", number)
    assert status["state"] == State.FAILED
    assert "남은 분석부터" in status["failure"]
    server.error = None
    drafts.again("나", number)
    drafts.run_one(server)
    assert drafts.status("나", number)["state"] == State.ANSWERED


def test_a_daily_limit_is_not_tried_again(drafts: Drafts) -> None:
    server = Server()
    server.error = DailyLimitError("x")
    number = drafts.add("나", QUESTIONS, "f")
    drafts.run_one(server)
    status = drafts.status("나", number)
    assert (status["state"], len(server.asked)) == (State.FAILED, 1)
    assert "하루 사용량" in status["failure"]


def test_a_long_analysis_gives_way(drafts: Drafts, clock: Clock) -> None:
    server = Server()
    first, second = drafts.add("나", QUESTIONS, "f"), drafts.add("남", QUESTIONS, "f")

    def wait() -> None:
        clock.now += 400

    server.then = wait
    drafts.run_one(server)
    assert drafts.status("나", first)["ahead"] == 1
    drafts.run_one(server)
    assert drafts.status("남", second)["asked"] == 2


@pytest.fixture
def port(drafts: Drafts) -> Iterator[int]:
    server = serve(drafts, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def call(port: int, method: str, path: str, body: object = None) -> tuple[int, dict[str, Any]]:
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request(method, path, json.dumps(body) if body is not None else None)
    response = connection.getresponse()
    return response.status, json.loads(response.read())


def test_the_api_server_drives_it(
    port: int, drafts: Drafts, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    asked = {"file": "f", "questions": [{"key": k, "messages": m} for k, m in QUESTIONS.items()]}
    status, made = call(port, "POST", "/drafts?owner=me", asked)
    assert status == 200
    address = f"/drafts/{made['id']}"
    assert call(port, "POST", "/drafts?owner=me", asked)[0] == 409
    assert call(port, "GET", f"{address}/answers?owner=me")[0] == 404
    drafts.run_one(Server())
    assert call(port, "GET", f"{address}?owner=me")[1]["state"] == "ANSWERED"
    assert set(call(port, "GET", f"{address}/answers?owner=me")[1]) == set(QUESTIONS)
    assert call(port, "GET", f"{address}?owner=you")[0] == 404
    assert call(port, "GET", address)[0] == 404
    found = call(port, "GET", "/drafts?owner=me")[1]
    assert (found["id"], found["file"]) == (made["id"], "f")
    assert call(port, "GET", "/drafts?owner=you") == (200, {})
    assert call(port, "DELETE", "/drafts?owner=you") == (200, {})
    assert call(port, "POST", f"{address}/again?owner=me")[0] == 200
    assert call(port, "DELETE", f"{address}?owner=me")[0] == 200
    assert call(port, "GET", f"{address}?owner=me")[0] == 404
    assert "비밀" not in caplog.text
