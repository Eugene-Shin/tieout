import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from eval.base_model.questions import load_questions
from eval.base_model.run import (
    Budget,
    Caller,
    RunError,
    cost,
    load_models,
    main,
    read_results,
    request_body,
    run_model,
)

KEY = "sk-or-test"
QUESTIONS = load_questions()[:3]
MODEL = load_models()[0]


def reply(content: str = "{}") -> httpx.Response:
    choice = {"message": {"content": content}, "finish_reason": "stop"}
    return httpx.Response(200, json={"choices": [choice], "provider": "P", "usage": {}})


def caller(
    handler: Callable[[httpx.Request], httpx.Response], budget: Budget | None = None
) -> Caller:
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return Caller(http, KEY, MODEL, "high", budget or Budget(1.0), sleep=lambda _: None)


def test_both_models_use_one_provider_without_fallback() -> None:
    models = load_models()
    assert len({model.provider for model in models}) == 1
    for model in models:
        body = request_body(model, QUESTIONS[0], "high")
        assert body["provider"]["only"] == [model.provider]
        assert body["provider"]["allow_fallbacks"] is False


def test_the_answer_is_not_sent() -> None:
    body = json.dumps(request_body(MODEL, QUESTIONS[0], "high"), ensure_ascii=False)
    assert "accept" not in body
    assert "rcept_no" not in body


def test_results_are_saved_and_not_asked_again(tmp_path: Path) -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.headers["Authorization"] == f"Bearer {KEY}"
        return reply()

    path = tmp_path / "m.jsonl"
    for repeat in (1, 2, 2):
        run_model(caller(handler), QUESTIONS, repeat, path)
    assert len(calls) == 6
    assert {(row["id"], row["repeat"]) for row in read_results(path)} == {
        (question.id, repeat) for question in QUESTIONS for repeat in (1, 2)
    }


def test_retries_then_gives_up() -> None:
    responses = [httpx.Response(429), httpx.Response(200, json={"error": "x"}), reply("ok")]
    assert caller(lambda _: responses.pop(0)).ask(QUESTIONS[0])["content"] == "ok"
    with pytest.raises(RunError, match="HTTP 503"):
        caller(lambda _: httpx.Response(503)).ask(QUESTIONS[0])


def test_a_refused_request_stops_the_run() -> None:
    with pytest.raises(RunError, match="HTTP 402"):
        caller(lambda _: httpx.Response(402, text="no credit")).ask(QUESTIONS[0])


def test_nothing_is_called_by_default(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "호출하지 않았다" in capsys.readouterr().out


def test_key_is_required(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert main(["--execute"]) == 2
    assert "OPENROUTER_API_KEY" in capsys.readouterr().err


def test_stops_before_the_budget_is_exceeded() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        choice = {"message": {"content": "{}"}, "finish_reason": "stop"}
        return httpx.Response(200, json={"choices": [choice], "usage": {"cost": 0.004}})

    budget = Budget(0.008)
    client = caller(handler, budget)
    client.ask(QUESTIONS[0])
    with pytest.raises(RunError, match="한도"):
        client.ask(QUESTIONS[1])
    assert len(calls) == 1
    assert budget.spent == pytest.approx(0.004)


def test_cost_falls_back_to_token_counts() -> None:
    usage = {"prompt_tokens": 1_000_000, "completion_tokens": 1_000_000}
    assert cost(MODEL, usage) == pytest.approx(MODEL.input_price + MODEL.output_price)
    assert cost(MODEL, usage | {"cost": 0.5}) == 0.5
