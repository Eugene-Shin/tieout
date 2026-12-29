"""다른 작업이 GPU를 오래 쓰거나 멈춤 파일이 있으면 양보한다."""

from pathlib import Path

import pytest

from training import courtesy
from training.courtesy import Courtesy


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_a_short_spike_is_ignored_but_a_lasting_one_yields() -> None:
    clock, used = Clock(), [5000.0]
    polite = Courtesy(lambda: used[0], clock)
    assert polite.reason() is None
    clock.now = 30
    assert polite.reason() is None
    # 잠깐 줄었다가 다시 쓰면 처음부터 다시 잰다.
    used[0] = 100
    clock.now = 50
    assert polite.reason() is None
    used[0] = 5000
    clock.now = 70
    assert polite.reason() is None
    clock.now = 131
    assert "약 4.9GB" in (polite.reason() or "")


def test_no_gpu_means_no_yield() -> None:
    assert Courtesy(lambda: None).reason() is None


def test_the_pause_file_yields_at_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pause = tmp_path / "PAUSE"
    monkeypatch.setenv("TIEOUT_PAUSE_FILE", str(pause))
    polite = Courtesy(lambda: 0.0)
    assert polite.reason() is None
    pause.touch()
    assert "멈춤 파일" in (polite.reason() or "")


def test_others_are_what_is_left_after_our_share(monkeypatch: pytest.MonkeyPatch) -> None:
    torch = pytest.importorskip("torch")
    mib = 1024**2
    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    monkeypatch.setattr(torch.cuda, "mem_get_info", lambda: (20000 * mib, 48000 * mib))
    monkeypatch.setattr(torch.cuda, "memory_reserved", lambda: 19000 * mib)
    monkeypatch.setenv("TIEOUT_GPU_BASELINE_MIB", "1000")
    # 사용 28,000 − 우리 19,000 − 문맥 1,024 − vLLM 2,000 − 바탕 1,000
    assert courtesy.others_mib(2000) == 28000 - 19000 - 1024 - 2000 - 1000
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    assert courtesy.others_mib() is None


def test_what_is_seen_right_after_starting_counts_as_ours() -> None:
    """같은 프로세스의 vLLM처럼 torch가 세지 않는 우리 몫은 다른 작업으로 세지 않는다."""
    clock, used = Clock(), [20000.0]
    polite = Courtesy(lambda: used[0], clock)
    polite.calibrate()
    clock.now = 100
    assert polite.reason() is None
    used[0] = 25000
    polite.reason()
    clock.now = 200
    assert "약 4.9GB" in (polite.reason() or "")


def test_a_unit_that_would_end_after_the_deadline_is_not_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TIEOUT_DEADLINE", raising=False)
    assert courtesy.too_late(10**9) is None
    monkeypatch.setenv("TIEOUT_DEADLINE", "2026-12-31T10:00:00+09:00")
    nine = 1_798_675_200.0  # 2026-12-31 09:00 KST
    assert courtesy.too_late(1800, now=lambda: nine) is None
    assert courtesy.too_late(3600, now=lambda: nine) is not None


def test_the_pace_keeps_the_longest_unit() -> None:
    clock = Clock()
    pace = courtesy.Pace(clock)
    clock.now = 100
    assert pace.tick() == 100
    clock.now = 130
    assert pace.tick() == 100
    clock.now = 400
    assert pace.tick() == 270
