"""OpenAI 호환 서버의 모델을 부른다. 어떤 모델을 쓸지는 models.yaml이 정한다."""

import os
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import yaml
from pydantic import BaseModel, ConfigDict

MODELS_FILE = Path(__file__).with_name("models.yaml")
_MAX_ATTEMPTS = 3
# 생각이 길면 답 하나에 몇 분이 걸린다.
_TIMEOUT = httpx.Timeout(600, connect=15)


class ModelError(Exception):
    """모델에서 답을 받지 못했다. 메시지에 보낸 내용을 담지 않는다."""


class Endpoint(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    url: str
    model: str
    max_tokens: int
    # 인증키가 든 환경 변수의 이름.
    key_env: str | None = None
    external: bool = False
    # 요청에 그대로 더하는 값.
    options: dict[str, Any] = {}


@dataclass(frozen=True, slots=True)
class Reply:
    content: str
    # 길이 제한에 걸려 끝맺지 못했으면 False.
    finished: bool
    # 서버가 알려 준 모델 이름.
    model: str
    usage: Mapping[str, Any]
    seconds: float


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
    ) -> None:
        self.endpoint = endpoint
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
            "messages": list(messages),
            "max_tokens": self.endpoint.max_tokens,
            **self.endpoint.options,
        }
        problem = ""
        for attempt in range(_MAX_ATTEMPTS):
            if attempt:
                self._sleep(5.0 * 2**attempt)
            started = time.monotonic()
            try:
                response = self._http.post(self.endpoint.url, headers=self._headers, json=body)
            except httpx.TransportError as error:
                problem = type(error).__name__
                continue
            if response.status_code == 429 or response.status_code >= 500:
                problem = f"HTTP {response.status_code}"
                continue
            if response.status_code != 200:
                # 서버가 보낸 글에는 질문이 되풀이될 수 있어 상태 코드만 남긴다.
                raise ModelError(f"HTTP {response.status_code}")
            reply = self._read(response, time.monotonic() - started)
            if reply is not None:
                return reply
            # 업체 쪽 오류는 HTTP 200에 error만 담겨 오기도 한다.
            problem = "답이 없는 응답"
        raise ModelError(f"{_MAX_ATTEMPTS}번 실패 ({problem})")

    def _read(self, response: httpx.Response, seconds: float) -> Reply | None:
        try:
            body = response.json()
            choice = body["choices"][0]
            content = choice["message"].get("content") or ""
        except (ValueError, LookupError, TypeError, AttributeError):
            return None
        return Reply(
            content=content,
            finished=choice.get("finish_reason") != "length",
            model=str(body.get("model") or self.endpoint.model),
            usage=body.get("usage") or {},
            seconds=round(seconds, 1),
        )
