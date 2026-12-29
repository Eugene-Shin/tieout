"""OpenAI 호환 서버의 모델을 부른다. 어떤 모델을 쓸지는 models.yaml이 정한다."""

import os
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import yaml
from pydantic import BaseModel, ConfigDict

from worker.harness.pace import Pace

DAILY_LIMIT = "모델 서버의 하루 한도를 모두 씀"
# 물을 것을 모으기만 했다(patience.Collector). 답을 받아 다시 하면 이어진다.
COLLECTED = "물을 질문으로 모아 둠"
STOPPED = "그만둔 질문"
_UNTHOUGHT = "생각하지 않은 답"
MODELS_FILE = Path(__file__).with_name("models.yaml")
# 다시 묻기 전에 기다리는 시간은 두 배씩 늘려 여기까지. 붐비는 서버는 곧바로 거절한다.
_LONGEST_WAIT = 20.0
# 서버가 기다리라고 한 시간은 여기까지 따른다. 분당 한도는 1분이면 풀린다.
_LONGEST_TOLD = 65.0
_RETRY_AFTER = re.compile(r'(?:retry in |"retryDelay":\s*")([\d.]+)s')
# Gemini의 OpenAI 호환 주소는 생각한 글을 답 앞에 붙여 보내기도 한다. 답이 아니라 떼어 낸다.
_THOUGHT = re.compile(r"\A\s*<thought>.*?(?:</thought>|\Z)", re.DOTALL)
_PER_DAY = re.compile(r"PerDay|per day")
# 보내기 전에 어림하는 한 글자의 토큰 수. 실제 질문 26개는 0.57~0.72였다(2026-12-29).
_TOKENS_PER_LETTER = 0.75
# 생각이 길면 답 하나에 몇 분이 걸린다.
_TIMEOUT = httpx.Timeout(600, connect=15)


class ModelError(Exception):
    """모델에서 답을 받지 못했다. 메시지에 보낸 내용을 담지 않는다."""


class BusyError(ModelError):
    """여러 번 물어도 모델 서버가 받지 않았다. 다른 질문도 마찬가지다."""


class DailyLimitError(BusyError):
    """모델 서버의 하루 한도를 모두 썼다. 기다려도 오늘은 풀리지 않는다."""


class Endpoint(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    url: str
    model: str
    max_tokens: int
    # 인증키가 든 환경 변수의 이름.
    key_env: str | None = None
    external: bool = False
    # 붐비거나 분당 한도에 걸렸을 때 처음까지 합해 몇 번 묻는지.
    max_attempts: int = 3
    # 요청에 그대로 더하는 값.
    options: dict[str, Any] = {}
    # 시스템 지시 앞에 붙여 생각을 켜는 글. 있으면 생각하지 않은 답을 버리고 다시 묻는다.
    think_token: str = ""


@dataclass(frozen=True, slots=True)
class Reply:
    content: str
    # 길이 제한에 걸려 끝맺지 못했으면 False.
    finished: bool
    # 서버가 알려 준 모델 이름.
    model: str
    usage: Mapping[str, Any]
    seconds: float


def _has_thought(usage: Mapping[str, Any]) -> bool:
    """Gemini의 OpenAI 호환 주소는 생각한 토큰을 total_tokens에만 넣는다."""
    counts = [
        usage.get(name) or 0 for name in ("total_tokens", "prompt_tokens", "completion_tokens")
    ]
    return bool(counts[0] > counts[1] + counts[2])


def load_endpoints(path: Path = MODELS_FILE) -> dict[str, Endpoint]:
    listed = [Endpoint.model_validate(e) for e in yaml.safe_load(path.read_text(encoding="utf-8"))]
    endpoints = {endpoint.name: endpoint for endpoint in listed}
    if len(endpoints) != len(listed):
        raise ValueError(f"{path.name}: 모델 이름이 겹친다")
    return endpoints


class ChatModel:
    def __init__(
        self,
        endpoint: Endpoint,
        http: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        is_wanted: Callable[[], bool] = lambda: True,
        pace: Pace | None = None,
    ) -> None:
        """is_wanted가 False이면 다시 묻기를 그만둔다. 여러 스레드가 함께 물어도 된다."""
        self.endpoint = endpoint
        self.pace = pace or Pace(0)
        self._is_wanted = is_wanted
        self._http = http or httpx.Client(timeout=_TIMEOUT)
        self._sleep = sleep
        self._headers = {}
        if endpoint.key_env is not None:
            key = os.environ.get(endpoint.key_env, "")
            if not key:
                raise ValueError(f"환경 변수 {endpoint.key_env}가 없다 (.env.example 참고)")
            self._headers["Authorization"] = f"Bearer {key}"

    def ask(self, messages: Sequence[Mapping[str, str]]) -> Reply:
        body = {
            "model": self.endpoint.model,
            "messages": [
                {**m, "content": self.endpoint.think_token + m["content"]}
                if m["role"] == "system"
                else m
                for m in messages
            ],
            "max_tokens": self.endpoint.max_tokens,
            **self.endpoint.options,
        }
        tokens = round(sum(len(m["content"]) for m in messages) * _TOKENS_PER_LETTER)
        problem = ""
        wait = 0.0
        for attempt in range(self.endpoint.max_attempts):
            if attempt:
                self._sleep(max(min(5.0 * 2**attempt, _LONGEST_WAIT), min(wait, _LONGEST_TOLD)))
                wait = 0.0
            self.pace.wait(tokens)
            if not self._is_wanted():
                raise ModelError(STOPPED)
            started = time.monotonic()
            try:
                response = self._http.post(self.endpoint.url, headers=self._headers, json=body)
            except httpx.TransportError as error:
                problem = type(error).__name__
                continue
            if response.status_code == 429:
                if _PER_DAY.search(response.text):
                    raise DailyLimitError(DAILY_LIMIT)
                if told := _RETRY_AFTER.search(response.text):
                    wait = float(told[1]) + 1
            if response.status_code == 429 or response.status_code >= 500:
                problem = f"HTTP {response.status_code}"
                continue
            if response.status_code != 200:
                # 서버가 보낸 글에는 질문이 되풀이될 수 있어 상태 코드만 남긴다.
                raise ModelError(f"HTTP {response.status_code}")
            reply = self._read(response, time.monotonic() - started)
            if reply is not None and (used := reply.usage.get("prompt_tokens")):
                self.pace.settle(tokens, used)
            if reply is not None and self.endpoint.think_token and not _has_thought(reply.usage):
                problem = _UNTHOUGHT
                continue
            if reply is not None:
                return reply
            # 업체 쪽 오류는 HTTP 200에 error만 담겨 오기도 한다.
            problem = "답이 없는 응답"
        failed = f"{self.endpoint.max_attempts}번 실패 ({problem})"
        raise ModelError(failed) if problem == _UNTHOUGHT else BusyError(failed)

    def _read(self, response: httpx.Response, seconds: float) -> Reply | None:
        try:
            body = response.json()
            choice = body["choices"][0]
            content = _THOUGHT.sub("", choice["message"].get("content") or "")
        except (ValueError, LookupError, TypeError, AttributeError):
            return None
        return Reply(
            content=content,
            finished=choice.get("finish_reason") != "length",
            model=str(body.get("model") or self.endpoint.model),
            usage=body.get("usage") or {},
            seconds=round(seconds, 1),
        )
