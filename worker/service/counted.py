"""모델 서버에 보낸 질문과 답을 받지 못한 질문의 수. 운영 화면에서 서버가 얼마나 붐비는지 본다."""

import threading

from worker.harness.pace import Pace


class CountedPace(Pace):
    """질문을 보낼 때마다 wait를, 답을 받을 때마다 settle을 부르는 것(harness/model.py)으로 센다."""

    def __init__(self, tokens_per_minute: int) -> None:
        super().__init__(tokens_per_minute)
        self._counting = threading.Lock()
        self._sent = self._answered = 0

    def wait(self, tokens: int) -> None:
        super().wait(tokens)
        with self._counting:
            # 0은 rest가 쉬기만 하는 것이다.
            self._sent += tokens > 0

    def settle(self, guessed: int, used: int) -> None:
        super().settle(guessed, used)
        with self._counting:
            self._answered += 1

    def take(self) -> tuple[int, int]:
        """지난번에 부른 뒤로 보낸 수와 답을 받지 못한 수."""
        with self._counting:
            counts = self._sent, max(0, self._sent - self._answered)
            self._sent = self._answered = 0
            return counts
