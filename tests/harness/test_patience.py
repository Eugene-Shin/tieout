import pytest

from worker.harness.model import Endpoint, ModelError, Reply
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


def test_it_rests_for_the_tokens_it_used_and_stops_in_time() -> None:
    now, rests = [0.0], []

    def sleep(seconds: float) -> None:
        rests.append(seconds)
        now[0] += seconds

    model = PatientModel(
        Server(),
        ENDPOINT,
        known={question_key(ENDPOINT, asked("아는 것")): Reply("답", True, "m", {}, 1)},
        keep=lambda *_: None,
        tokens_per_minute=4000,
        seconds=20,
        clock=lambda: now[0],
        sleep=sleep,
    )
    model.ask(asked("가"))
    model.ask(asked("나"))
    assert rests == [15, 15]
    with pytest.raises(ModelError, match=OUT_OF_TIME):
        model.ask(asked("다"))
    assert model.ask(asked("아는 것")).content == "답"
