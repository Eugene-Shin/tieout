import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from worker.harness.model import (
    ChatModel,
    DailyLimitError,
    Endpoint,
    ModelError,
    load_endpoints,
)
from worker.harness.pace import Pace

ENDPOINT = Endpoint(
    name="시험",
    url="http://model.test/v1/chat/completions",
    model="base",
    max_tokens=100,
    options={"chat_template_kwargs": {"enable_thinking": True}},
)
ASKED = [{"role": "user", "content": "질문"}]
BODY = {
    "model": "base-v1",
    "choices": [{"message": {"content": "답"}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 3, "completion_tokens": 5},
}


def chat(
    handler: Callable[[httpx.Request], httpx.Response], endpoint: Endpoint = ENDPOINT
) -> ChatModel:
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return ChatModel(endpoint, http, sleep=lambda _: None)


def test_the_request_carries_the_endpoint_options() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=BODY)

    reply = chat(handler).ask(ASKED)
    assert (reply.content, reply.finished, reply.model) == ("답", True, "base-v1")
    assert reply.usage == {"prompt_tokens": 3, "completion_tokens": 5}
    assert json.loads(seen[0].content) == {
        "model": "base",
        "messages": ASKED,
        "max_tokens": 100,
        "chat_template_kwargs": {"enable_thinking": True},
    }
    assert "authorization" not in seen[0].headers


def test_the_system_message_starts_with_the_think_token() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={**BODY, "usage": {"total_tokens": 9}})

    asked = [{"role": "system", "content": "지시"}, *ASKED]
    endpoint = ENDPOINT.model_copy(update={"think_token": "<|think|>\n"})
    chat(handler, endpoint).ask(asked)
    assert json.loads(seen[0].content)["messages"] == [
        {"role": "system", "content": "<|think|>\n지시"},
        *ASKED,
    ]
    assert asked[0]["content"] == "지시"


@pytest.mark.parametrize(
    ("usage", "thought"),
    [
        # Gemini는 생각한 토큰을 합계에만 넣는다.
        ({"prompt_tokens": 3, "completion_tokens": 5, "total_tokens": 90}, True),
        ({"prompt_tokens": 3, "completion_tokens": 5, "total_tokens": 8}, False),
        ({}, False),
    ],
)
def test_an_answer_without_thinking_is_asked_again(usage: dict[str, int], thought: bool) -> None:
    asked: list[httpx.Request] = []
    good = {"prompt_tokens": 3, "completion_tokens": 5, "total_tokens": 100}

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return httpx.Response(200, json={**BODY, "usage": usage if len(asked) == 1 else good})

    endpoint = ENDPOINT.model_copy(update={"think_token": "<|think|>\n"})
    reply = chat(handler, endpoint).ask(ASKED)
    assert len(asked) == (1 if thought else 2)
    assert reply.usage["total_tokens"] > 8


def test_a_model_that_never_thinks_gives_no_answer() -> None:
    usage = {"prompt_tokens": 3, "completion_tokens": 5, "total_tokens": 8}
    endpoint = ENDPOINT.model_copy(update={"think_token": "<|think|>\n"})
    with pytest.raises(ModelError, match="생각하지 않은 답"):
        chat(lambda _: httpx.Response(200, json={**BODY, "usage": usage}), endpoint).ask(ASKED)


def test_refused_requests_count_against_the_minute() -> None:
    sent, now, starts = list[httpx.Request](), [0.0], list[float]()

    def sleep(seconds: float) -> None:
        now[0] += seconds

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        starts.append(now[0])
        return httpx.Response(503) if len(sent) < 3 else httpx.Response(200, json=BODY)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    pace = Pace(60, clock=lambda: now[0], sleep=sleep)
    # 100글자를 75토큰으로 어림한다. 1초에 하나씩이라 75초마다 보낸다.
    ChatModel(ENDPOINT, http, sleep, pace=pace).ask([{"role": "user", "content": "가" * 100}])
    assert starts == [0, 75, 150]


def test_the_key_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    endpoint = ENDPOINT.model_copy(update={"key_env": "TEST_MODEL_KEY"})
    monkeypatch.delenv("TEST_MODEL_KEY", raising=False)
    with pytest.raises(ValueError, match="TEST_MODEL_KEY"):
        chat(lambda _: httpx.Response(200, json=BODY), endpoint)
    monkeypatch.setenv("TEST_MODEL_KEY", "k-1")
    headers: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        headers.append(request.headers["authorization"])
        return httpx.Response(200, json=BODY)

    chat(handler, endpoint).ask(ASKED)
    assert headers == ["Bearer k-1"]


def test_a_cut_answer_is_not_finished() -> None:
    cut = {**BODY, "choices": [{"message": {"content": None}, "finish_reason": "length"}]}
    reply = chat(lambda _: httpx.Response(200, json=cut)).ask(ASKED)
    assert (reply.content, reply.finished) == ("", False)


@pytest.mark.parametrize(
    "first",
    [
        httpx.Response(503),
        httpx.Response(429),
        httpx.Response(200, json={"error": {"message": "과부하"}}),
        httpx.Response(200, text="<html>"),
        httpx.ConnectError("끊김"),
    ],
)
def test_a_passing_problem_is_retried(first: httpx.Response | Exception) -> None:
    answers: list[httpx.Response | Exception] = [first, httpx.Response(200, json=BODY)]

    def handler(_: httpx.Request) -> httpx.Response:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    assert chat(handler).ask(ASKED).content == "답"


def test_a_refused_request_is_not_retried_and_does_not_repeat_the_input() -> None:
    calls = []

    def handler(_: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(400, text="잘못된 입력: 자산총계 1,204")

    with pytest.raises(ModelError) as caught:
        chat(handler).ask(ASKED)
    assert len(calls) == 1
    assert "400" in str(caught.value)
    assert "자산총계" not in str(caught.value)


def test_it_gives_up_after_repeated_failures() -> None:
    calls = []

    def handler(_: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(500)

    with pytest.raises(ModelError, match="HTTP 500"):
        chat(handler).ask(ASKED)
    assert len(calls) == 3


def limited(quota: str, message: str) -> httpx.Response:
    violation = {"violations": [{"quotaId": quota}]}
    return httpx.Response(429, json=[{"error": {"message": message, "details": [violation]}}])


def test_it_waits_as_long_as_the_server_asks() -> None:
    answers = [
        limited("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "Please retry in 41.5s."),
        *(httpx.Response(503) for _ in range(5)),
        httpx.Response(200, json=BODY),
    ]
    waits: list[float] = []
    http = httpx.Client(transport=httpx.MockTransport(lambda _: answers.pop(0)))
    endpoint = ENDPOINT.model_copy(update={"max_attempts": 7})
    assert ChatModel(endpoint, http, sleep=waits.append).ask(ASKED).content == "답"
    assert waits == [42.5, 20, 20, 20, 20, 20]


@pytest.mark.parametrize(
    ("sent", "read"),
    [('<thought>{"가"}\n</thought>```json\n{}```', "```json\n{}```"), ("<thought>끊긴 생각", "")],
)
def test_thoughts_are_not_part_of_the_answer(sent: str, read: str) -> None:
    body = {"choices": [{"message": {"content": sent}, "finish_reason": "stop"}]}
    assert chat(lambda _: httpx.Response(200, json=body)).ask(ASKED).content == read


def test_a_daily_limit_is_not_waited_for() -> None:
    calls = []

    def handler(_: httpx.Request) -> httpx.Response:
        calls.append(1)
        return limited("GenerateRequestsPerDayPerProjectPerModel-FreeTier", "자산총계 1,204")

    with pytest.raises(DailyLimitError) as caught:
        chat(handler).ask(ASKED)
    assert len(calls) == 1
    assert "자산총계" not in str(caught.value)


def test_the_listed_models() -> None:
    endpoints = load_endpoints()
    assert endpoints["gemma-4-26b-a4b"].external
    assert endpoints["gemma-4-26b-a4b-gemini"].external
    assert not endpoints["local"].external


def test_two_models_cannot_share_a_name(tmp_path: Path) -> None:
    path = tmp_path / "models.yaml"
    entry = "- {name: a, url: 'http://x.test', model: m, max_tokens: 1}\n"
    path.write_text(entry * 2)
    with pytest.raises(ValueError, match="겹친다"):
        load_endpoints(path)
