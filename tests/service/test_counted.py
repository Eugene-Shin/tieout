import httpx
import pytest

from worker.harness.model import ChatModel, load_endpoints
from worker.service.counted import CountedPace


def test_every_question_sent_and_every_refusal_is_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    replies = iter([503, 429, 200])

    def answer(_: httpx.Request) -> httpx.Response:
        status = next(replies)
        usage = {"prompt_tokens": 5, "completion_tokens": 9, "total_tokens": 20}
        choice = {"message": {"content": "{}"}, "finish_reason": "stop"}
        return httpx.Response(status, json={"choices": [choice], "usage": usage})

    endpoint = next(iter(load_endpoints().values()))
    if endpoint.key_env:
        monkeypatch.setenv(endpoint.key_env, "시험")
    endpoint = endpoint.model_copy(update={"think_token": "", "key_env": None})
    pace = CountedPace(0)
    http = httpx.Client(transport=httpx.MockTransport(answer))
    model = ChatModel(endpoint, http, sleep=lambda _: None, pace=pace)
    model.ask([{"role": "user", "content": "질문"}])
    pace.rest()
    assert pace.take() == (3, 2)
    assert pace.take() == (0, 0)
