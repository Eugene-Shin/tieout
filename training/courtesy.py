"""다른 작업이 GPU를 쓰면 양보한다. 학습은 같은 GPU를 쓰는 다른 작업보다 뒤로 둔다.

학습과 답 모으기는 단계(또는 문제 묶음) 사이에 묻는다. 다른 작업이 일정 시간 넘게 GPU 메모리를
쓰고 있거나 PAUSE 파일이 있으면, 하던 곳까지 저장하고 YIELD_CODE로 끝나 GPU를 모두 비운다.
run.sh가 GPU가 빌 때까지 기다렸다가 같은 명령으로 저장한 곳부터 잇는다.

WSL의 nvidia-smi는 윈도우 쪽 프로그램을 프로세스별로 보여 주지 않는다. 그래서 GPU 전체 사용량에서
우리 몫(이 프로세스의 torch 메모리, CUDA 문맥, 떠 있는 vLLM)과 시작 때 잰 바탕(화면 표시 등)을
빼서 다른 작업의 몫을 어림한다. GPU 연산 자체의 우선순위를 낮추는 기능은 이 환경에 없다
(CUDA는 한 프로세스 안의 스트림 우선순위만 있고, 컴퓨트 모드 변경은 시스템 설정이라 하지 않는다).
"""

import os
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

# run.sh가 이 코드로 끝난 단계를 실패로 보지 않고, GPU가 빈 뒤 다시 실행한다.
YIELD_CODE = 75
# 다른 작업이 이만큼 넘게 쓰면 양보한다(MiB). 화면 표시처럼 잠깐 쓰는 작은 몫은 넘기지 않는다.
OTHERS_MIB = float(os.environ.get("TIEOUT_OTHERS_MIB", "3000"))
# 마감 시각(TIEOUT_DEADLINE)을 넘기기 전에 저장하고 끝날 때 쓰는 코드. run.sh는 다시 하지 않고
# 옮길 묶음을 만든다. 정해진 시각까지만 쓸 수 있는 컴퓨터를 위한 것이다.
DEADLINE_CODE = 76
# 이 시간 넘게 이어질 때만 양보한다. 멈췄다 켰다를 되풀이하지 않기 위해서다.
SUSTAIN_SECONDS = float(os.environ.get("TIEOUT_YIELD_AFTER", "60"))
# torch가 세지 않는 CUDA 문맥과 라이브러리 몫.
CONTEXT_MIB = 1024
MIB = 1024**2


def others_mib(ours_extra_mib: float = 0.0) -> float | None:
    """다른 작업이 쓰는 GPU 메모리(MiB). GPU가 없으면 None."""
    import torch

    if not torch.cuda.is_available():
        return None
    free, total = torch.cuda.mem_get_info()
    ours: float = torch.cuda.memory_reserved() / MIB + CONTEXT_MIB + ours_extra_mib
    baseline = float(os.environ.get("TIEOUT_GPU_BASELINE_MIB", "0"))
    used: float = (total - free) / MIB
    return used - ours - baseline


class Courtesy:
    def __init__(
        self,
        measure: Callable[[], float | None] = others_mib,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._measure = measure
        self._clock = clock
        self._since: float | None = None
        self._ours = 0.0

    def calibrate(self) -> None:
        """지금 보이는 몫을 우리 것으로 센다. GPU가 빈 것을 확인하고 시작한 직후에 부른다.
        torch가 세지 않는 우리 메모리(같은 프로세스의 vLLM, 별도 vLLM 프로세스)를 빼기 위해서다."""
        self._ours = max(self._measure() or 0.0, 0.0)

    def reason(self) -> str | None:
        """양보할 이유. 없으면 None."""
        pause = os.environ.get("TIEOUT_PAUSE_FILE")
        if pause and Path(pause).exists():
            return f"멈춤 파일({pause})이 있습니다"
        others = self._measure()
        if others is not None:
            others -= self._ours
        if others is None or others < OTHERS_MIB:
            self._since = None
            return None
        now = self._clock()
        if self._since is None:
            self._since = now
        if now - self._since < SUSTAIN_SECONDS:
            return None
        return f"다른 작업이 GPU 메모리 약 {others / 1024:.1f}GB를 쓰고 있습니다"


def deadline() -> datetime | None:
    """TIEOUT_DEADLINE(ISO 8601, 시간대 포함)."""
    text = os.environ.get("TIEOUT_DEADLINE", "").strip()
    return datetime.fromisoformat(text) if text else None


def too_late(room: float, now: Callable[[], float] = time.time) -> str | None:
    """다음 단위(room초)를 마치면 마감을 넘기는지. 넘기면 이유, 아니면 None."""
    end = deadline()
    if end is None or now() + room < end.timestamp():
        return None
    return f"마감 시각 {end.isoformat()} 전에 다음 단계를 마칠 수 없습니다"


class Pace:
    """단위 하나(학습 한 단계, 답 묶음 하나)에 걸린 가장 긴 시간을 기억해 마감 여유로 쓴다."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._last = clock()
        self.longest = 0.0

    def tick(self) -> float:
        now = self._clock()
        self.longest = max(self.longest, now - self._last)
        self._last = now
        return self.longest
