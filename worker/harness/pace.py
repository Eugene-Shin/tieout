"""함께 묻는 스레드가 나눠 쓰는 분당 토큰 한도와 모델이 돈 시간."""

import threading
import time
from collections.abc import Callable


class Pace:
    """분당 입력 토큰 한도를 넘지 않게 보내는 때를 늦춘다."""

    def __init__(
        self,
        tokens_per_minute: int,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """tokens_per_minute이 0이면 기다리지 않는다."""
        self._seconds = 60 / tokens_per_minute if tokens_per_minute else 0.0
        self._clock, self._sleep = clock, sleep
        self._lock = threading.Lock()
        # 다음 요청을 보내도 되는 때.
        self._free = clock()

    def wait(self, tokens: int) -> None:
        """차례를 잡고 기다린다. 거절된 요청도 한도에 드는 것으로 보고 보낼 때마다 부른다."""
        with self._lock:
            now = self._clock()
            start = max(now, self._free)
            self._free = start + tokens * self._seconds
        self._sleep(start - now)

    def settle(self, guessed: int, used: int) -> None:
        """어림한 토큰 수를 서버가 알려 준 수로 바로잡는다."""
        with self._lock:
            self._free += (used - guessed) * self._seconds

    def rest(self) -> None:
        """쓴 만큼 쉰다. 곧바로 다른 프로세스가 물어도 한도를 넘지 않는다."""
        self.wait(0)


class Meter:
    """모델이 돈 시간을 잰다. 함께 물은 질문의 겹친 시간은 GPU를 한 번만 쓴 것이라 한 번만 센다."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._spans: list[tuple[float, float]] = []

    def add(self, seconds: float) -> None:
        """방금 받은 답에 걸린 시간."""
        now = self._clock()
        self._spans.append((now - seconds, now))

    @property
    def seconds(self) -> float:
        total, counted = 0.0, float("-inf")
        for start, end in sorted(self._spans):
            total += max(0.0, end - max(start, counted))
            counted = max(counted, end)
        return total
