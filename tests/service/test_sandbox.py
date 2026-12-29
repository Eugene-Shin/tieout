from pathlib import Path

import pytest

from tests.harness.test_pipeline import filing
from worker.service import sandbox, verify_once
from worker.service.sandbox import Job, Reason, VerificationFailed, verify


def test_a_file_is_verified_in_another_process(tmp_path: Path) -> None:
    outcome = verify(Job(filing(tmp_path)))
    assert outcome.result["counts"]["errors"] == 1
    assert outcome.trace_id in outcome.trace
    assert (outcome.model_seconds, outcome.model_failed) == (0, False)


def test_a_private_file_leaves_nothing_in_the_trace(tmp_path: Path) -> None:
    trace = verify(Job(filing(tmp_path), private=True)).trace
    assert "content" not in trace
    assert "비공개회사" not in trace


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
    endpoint = verify_once._endpoint("local")
    assert (endpoint.url, endpoint.key_env) == (
        "http://gpu.test/v1/chat/completions",
        "TIEOUT_MODEL_KEY",
    )
