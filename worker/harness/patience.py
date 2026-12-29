"""모델에 묻는 일이 오래 걸려도 받은 답을 잃지 않게 한다.

받은 답은 바로 넘겨 저장하게 하고, 저장된 답이 있으면 다시 묻지 않는다. 분당 토큰 한도를 지키고,
정한 수를 다 묻거나 시간이 되면 새로 묻기를 멈춘다. 묻지 못한 항목의 판정은 바뀌지 않는다.
"""

import hashlib
import json
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import replace

from worker.harness.explain import Model
from worker.harness.model import COLLECTED, BusyError, Endpoint, ModelError, Reply
from worker.harness.pace import Meter

OVER_LIMIT = "한 공시에 묻는 질문의 상한을 넘어 묻지 않음"
OUT_OF_TIME = "정한 시간이 지나 묻지 못함"


def question_key(endpoint: Endpoint, messages: Sequence[Mapping[str, str]]) -> str:
    settings = [endpoint.name, endpoint.max_tokens, endpoint.options, endpoint.think_token]
    asked = [*settings, list(messages)]
    return hashlib.sha256(json.dumps(asked, ensure_ascii=False).encode()).hexdigest()


class Collector:
    """묻지 않고 물을 것을 모으기만 한다. 밖으로 나갈 수 없는 곳에서 쓴다."""

    def __init__(self) -> None:
        self.asked: list[list[dict[str, str]]] = []

    def ask(self, messages: list[dict[str, str]]) -> Reply:
        self.asked.append(messages)
        raise ModelError(COLLECTED)


class PatientModel:
    def __init__(
        self,
        model: Model,
        endpoint: Endpoint,
        *,
        known: Mapping[str, Reply],
        keep: Callable[[str, Reply], None],
        most: int = 0,
        seconds: float = float("inf"),
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """most가 0이면 제한하지 않는다. seconds가 지나면 새로 묻지 않는다."""
        self.endpoint = endpoint
        self._model, self._known, self._keep = model, known, keep
        self._most, self._clock = most, clock
        self._end = clock() + seconds
        self._lock = threading.Lock()
        # 지금까지 물은 질문의 수.
        self.questions = 0
        self._meter = Meter(clock)
        self._asked: set[str] = set()
        # 이번에 받은 답.
        self._received: dict[str, Reply] = {}
        # 답을 받지 못한 질문과 까닭. 이번에는 다시 묻지 않는다.
        self._failed: dict[str, str] = {}
        self._busy = ""

    @property
    def seconds(self) -> float:
        """모델이 돈 시간."""
        return self._meter.seconds

    def ask(self, messages: list[dict[str, str]]) -> Reply:
        key = question_key(self.endpoint, messages)
        with self._lock:
            # 고쳐 달라고 되묻거나 잘린 답을 다시 묻는 것은 같은 질문으로 센다.
            if key not in self._asked and all(m["role"] != "assistant" for m in messages):
                if self._most and self.questions >= self._most:
                    raise ModelError(OVER_LIMIT)
                self._asked.add(key)
                self.questions += 1
            if (reply := self._received.get(key)) is not None:
                return reply
            if (reply := self._known.get(key)) is not None:
                return replace(reply, seconds=0)
            # 답하지 않는 서버에는 남은 질문도 묻지 않는다.
            if problem := self._failed.get(key) or self._busy:
                raise ModelError(problem)
            if self._clock() >= self._end:
                raise ModelError(OUT_OF_TIME)
        try:
            reply = self._model.ask(messages)
        except ModelError as error:
            self._failed[key] = str(error)
            if isinstance(error, BusyError):
                self._busy = str(error)
            raise
        with self._lock:
            self._meter.add(reply.seconds)
            if reply.finished and reply.content:
                self._received[key] = reply
                self._keep(key, reply)
        return reply

    def ask_all(self, questions: Sequence[list[dict[str, str]]], at_once: int) -> None:
        """여러 질문을 함께 묻는다. 받은 답은 ask가 돌려주고, 못 받은 까닭도 그때 알린다."""

        def ask(messages: list[dict[str, str]]) -> None:
            with suppress(ModelError):
                self.ask(messages)

        with ThreadPoolExecutor(at_once) as pool:
            for _ in pool.map(ask, questions):
                pass
