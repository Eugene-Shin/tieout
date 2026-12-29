import json
import threading
from collections.abc import Iterator, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from tests.harness.test_explain import text
from tests.harness.test_link import CASH, RECEIVABLE, TRADE, body
from tests.harness.test_pipeline import filing
from worker.service import sandbox, verify_once
from worker.service.sandbox import Job, Reason, VerificationFailed, verify


def test_a_file_is_verified_in_another_process(tmp_path: Path) -> None:
    outcome = verify(Job(filing(tmp_path)))
    assert outcome.result["counts"]["errors"] == 1
    assert outcome.trace_id in outcome.trace
    assert (outcome.model_seconds, outcome.model_failed) == (0, False)


def test_an_unreadable_file_is_told_apart_from_a_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = tmp_path / "비밀.zip"
    broken.write_text("아님")
    with pytest.raises(VerificationFailed) as raised:
        verify(Job(broken))
    assert raised.value.reason is Reason.UNREADABLE
    assert "비밀" not in str(raised.value)
    monkeypatch.setattr(sandbox, "CODE_TIMEOUT", 0.01)
    with pytest.raises(VerificationFailed) as raised:
        verify(Job(filing(tmp_path)))
    assert raised.value.reason is Reason.CRASHED


def test_secrets_are_not_passed_to_the_process(monkeypatch: pytest.MonkeyPatch) -> None:
    passed = set(sandbox._PASSED) | set(sandbox._MODEL_PASSED)
    assert not {"OPENDART_API_KEY", "TIEOUT_DB_DSN", "PGPASSWORD"} & passed
    monkeypatch.setenv("TIEOUT_MODEL_URL", "http://gpu.test/v1/chat/completions")
    monkeypatch.setenv("TIEOUT_MODEL_KEY", "k")
    endpoint = verify_once.endpoint_of("local")
    assert (endpoint.url, endpoint.key_env) == (
        "http://gpu.test/v1/chat/completions",
        "TIEOUT_MODEL_KEY",
    )


@pytest.fixture
def model_server(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[bytes]]:
    """받은 질문을 모아 두고 늘 같은 답을 하는 모델 서버."""
    asked: list[bytes] = []
    choice = {"message": {"content": text()}, "finish_reason": "stop"}
    answer = json.dumps({"choices": [choice], "model": "m", "usage": {"prompt_tokens": 9}}).encode()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            asked.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.send_header("Content-Length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)

        def log_message(self, *_: object) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        monkeypatch.setenv("TIEOUT_MODEL_URL", f"http://127.0.0.1:{server.server_port}/")
        monkeypatch.delenv("HTTPS_PROXY", raising=False)
        yield asked
        server.shutdown()


def test_answers_are_handed_over_as_they_come(tmp_path: Path, model_server: list[bytes]) -> None:
    file, news = filing(tmp_path), list[Mapping[str, Any]]()
    outcome = verify(Job(file, model="local"), news.append)
    assert not outcome.model_failed
    expected, received = news
    assert (expected, received["asked"], len(model_server)) == ({"questions": 1}, 1, 1)
    # 받아 둔 답이 있으면 묻지 않고, 쓴 시간도 다시 세지 않는다.
    answers = {received["key"]: received["reply"]}
    again = verify(Job(file, model="local", answers=answers))
    assert (len(model_server), again.model_seconds) == (1, 0)
    assert again.result == outcome.result


def test_it_comes_back_when_the_time_is_up(
    tmp_path: Path, model_server: list[bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sandbox, "MODEL_SECONDS", 0)
    outcome = verify(Job(filing(tmp_path), model="local"))
    assert (outcome.model_failed, model_server) == (True, [])


def test_questions_are_asked_at_once_and_resumed(
    tmp_path: Path, model_server: list[bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TIEOUT_MODEL_AT_ONCE", "3")
    source, file = body(tmp_path, [CASH, RECEIVABLE], [CASH, TRADE]), filing(tmp_path)
    news = list[Mapping[str, Any]]()
    outcome = verify(Job(file, source, model="local"), news.append)
    asked = len(model_server)
    assert news[0] == {"questions": 2}
    assert [n["asked"] for n in news[1:3]] == [1, 2]
    # 하나만 받고 끊겼으면 나머지만 묻고, 진행한 수도 이어서 센다.
    more = list[Mapping[str, Any]]()
    again = verify(
        Job(file, source, model="local", answers={news[1]["key"]: news[1]["reply"]}), more.append
    )
    assert (more[0], more[1]["asked"]) == ({"questions": 2}, 2)
    assert len(model_server) == 2 * asked - 1
    assert again.result == outcome.result
