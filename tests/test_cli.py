from pathlib import Path

import pytest

from tests.xbrl_builder import build, load_case
from worker.cli import main

CASES = "tests/fixtures/calculation"


@pytest.mark.parametrize(("case", "code"), [("valid", 0), ("violation", 1)])
def test_verify_exit_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], case: str, code: int
) -> None:
    path = build(tmp_path / "r.zip", load_case(f"{CASES}/{case}.json")[0])
    assert main(["verify", str(path)]) == code
    assert ("[오류]" in capsys.readouterr().out) is bool(code)


def test_relations(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = build(tmp_path / "r.zip", load_case(f"{CASES}/valid.json")[0])
    assert main(["relations", str(path)]) == 0
    assert "계산 관계 3개" in capsys.readouterr().out


def test_fetch_needs_a_key(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("OPENDART_API_KEY", raising=False)
    assert main(["fetch", "20260310002820"]) == 2
    assert "OPENDART_API_KEY" in capsys.readouterr().err


def test_not_a_zip(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "r.zip"
    path.write_text("아님")
    assert main(["verify", str(path)]) == 2
    assert "압축" in capsys.readouterr().err
