import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from worker.harness.model import BusyError, Endpoint, ModelError, Reply
from worker.harness.pace import Meter, Pace
from worker.harness.patience import OUT_OF_TIME, OVER_LIMIT, PatientModel, question_key

ENDPOINT = Endpoint(name="시험", url="http://model.test", model="m", max_tokens=10)


def asked(text: str) -> list[dict[str, str]]:
    return [{"role": "user", "content": text}]


class Server:
    def __init__(self, *, finished: bool = True) -> None:
        self.texts: list[str] = []
        self.finished = finished

    def ask(self, messages: list[dict[str, str]]) -> Reply:
        self.texts.append(messages[-1]["content"])
        return Reply("답", self.finished, "m", {"prompt_tokens": 1000}, 2.0)


def test_a_known_answer_is_not_asked_again() -> None:
    kept: dict[str, Reply] = {}
    first = PatientModel(Server(), ENDPOINT, known={}, keep=kept.__setitem__)
    first.ask(asked("가"))
    assert list(kept) == [question_key(ENDPOINT, asked("가"))]
    server = Server()
    again = PatientModel(server, ENDPOINT, known=kept, keep=kept.__setitem__)
    assert (again.ask(asked("가")).content, again.ask(asked("가")).seconds) == ("답", 0)
    again.ask(asked("나"))
    assert server.texts == ["나"]
    other = ENDPOINT.model_copy(update={"options": {"seed": 1}})
    assert question_key(other, asked("가")) not in kept
    thinking = ENDPOINT.model_copy(update={"think_token": "<|think|>"})
    assert question_key(thinking, asked("가")) not in kept


def test_a_cut_answer_is_not_kept() -> None:
    kept: dict[str, Reply] = {}
    model = PatientModel(Server(finished=False), ENDPOINT, known={}, keep=kept.__setitem__)
    model.ask(asked("가"))
    assert not kept


def test_corrections_do_not_count_as_questions() -> None:
    model = PatientModel(Server(), ENDPOINT, known={}, keep=lambda *_: None, most=1)
    model.ask(asked("가"))
    model.ask(asked("가"))
    model.ask([*asked("가"), {"role": "assistant", "content": "답"}, *asked("고쳐")])
    with pytest.raises(ModelError, match=OVER_LIMIT):
        model.ask(asked("나"))


def test_it_stops_in_time() -> None:
    now = [0.0]
    model = PatientModel(
        Server(),
        ENDPOINT,
        known={question_key(ENDPOINT, asked("아는 것")): Reply("답", True, "m", {}, 1)},
        keep=lambda *_: None,
        seconds=20,
        clock=lambda: now[0],
    )
    model.ask(asked("가"))
    now[0] = 20
    with pytest.raises(ModelError, match=OUT_OF_TIME):
        model.ask(asked("다"))
    assert model.ask(asked("아는 것")).content == "답"


def test_questions_asked_at_once_are_not_asked_again() -> None:
    together = threading.Barrier(3, timeout=10)
    server, kept = Server(), list[str]()

    class Slow:
        def ask(self, messages: list[dict[str, str]]) -> Reply:
            # 셋이 함께 와야 지나간다.
            together.wait()
            return server.ask(messages)

    model = PatientModel(Slow(), ENDPOINT, known={}, keep=lambda key, _: kept.append(key), most=3)
    model.ask_all([asked(text) for text in ("가", "나", "다")], at_once=3)
    assert sorted(server.texts) == ["가", "나", "다"]
    assert len(kept) == 3
    assert model.ask(asked("나")).seconds == 2
    assert len(server.texts) == 3
    with pytest.raises(ModelError, match=OVER_LIMIT):
        model.ask(asked("라"))


def test_a_silent_server_is_not_asked_the_rest() -> None:
    class Silent(Server):
        def ask(self, messages: list[dict[str, str]]) -> Reply:
            super().ask(messages)
            raise BusyError("HTTP 503")

    server = Silent()
    model = PatientModel(server, ENDPOINT, known={}, keep=lambda *_: None)
    model.ask_all([asked(text) for text in ("가", "나", "다")], at_once=1)
    with pytest.raises(ModelError, match="503"):
        model.ask(asked("나"))
    assert server.texts == ["가"]


def test_requests_wait_so_the_tokens_of_a_minute_stay_under_the_limit() -> None:
    now, rests = [0.0], []

    def sleep(seconds: float) -> None:
        rests.append(seconds)
        now[0] += seconds

    pace = Pace(6000, clock=lambda: now[0], sleep=sleep)
    pace.wait(1500)
    pace.wait(1500)
    assert rests == [0, 15]
    # 실제로는 1,000개였다.
    pace.settle(1500, 1000)
    pace.wait(1500)
    assert rests[2] == pytest.approx(10)
    # 끝날 때 쉬어 두면 바로 이어 묻는 다른 프로세스도 한도를 넘지 않는다.
    pace.rest()
    assert rests[3] == pytest.approx(15)


def test_many_threads_share_one_pace() -> None:
    lock, rests = threading.Lock(), list[float]()

    def sleep(seconds: float) -> None:
        with lock:
            rests.append(round(seconds))

    pace = Pace(6000, clock=lambda: 0.0, sleep=sleep)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(pace.wait, [1000] * 8))
    assert sorted(rests) == [10 * n for n in range(8)]


def test_a_question_without_an_answer_does_not_stop_the_others() -> None:
    class Picky(Server):
        def ask(self, messages: list[dict[str, str]]) -> Reply:
            reply = super().ask(messages)
            if messages[0]["content"] == "가":
                raise ModelError("HTTP 400")
            return reply

    server = Picky()
    model = PatientModel(server, ENDPOINT, known={}, keep=lambda *_: None)
    model.ask_all([asked("가"), asked("나")], at_once=1)
    assert model.ask(asked("나")).content == "답"
    with pytest.raises(ModelError, match="400"):
        model.ask(asked("가"))
    assert server.texts == ["가", "나"]


def test_overlapping_answers_are_counted_once() -> None:
    now = [10.0]
    meter = Meter(lambda: now[0])
    meter.add(5)  # 5~10
    now[0] = 12
    meter.add(10)  # 2~12
    now[0] = 30
    meter.add(3)  # 27~30
    assert meter.seconds == 13
