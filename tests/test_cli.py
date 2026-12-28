from pathlib import Path

import pytest

from tests.xbrl_builder import NAMESPACES, FactSpec, ReportSpec, build, load_case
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


def test_info_shows_metadata_and_unmapped_items(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    spec = ReportSpec(
        facts=[FactSpec("ifrs-full_Assets", "3000000"), FactSpec("entity00000001_A", "1")],
        relations=[],
        labels={"entity00000001_A": "자체 항목"},
        document={
            "DocumentTitle": [("ko", "사업보고서")],
            "DomesticExchange": [("ko", "코스닥시장상장법인")],
        },
    )
    assert main(["info", str(build(tmp_path / "r.zip", spec))]) == 0
    out = capsys.readouterr().out
    for text in ("사업보고서", "코스닥시장상장법인", "2024-06-30", "3,000,000", "XBRL에 없음"):
        assert text in out
    assert "entity00000001_A  자체 항목 (회사가 만든 항목)" in out


@pytest.mark.parametrize("command", ["verify", "info"])
def test_warns_about_an_unregistered_taxonomy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    dart = "http://dart.fss.or.kr/taxonomy/2027-03-31/ifrs/dart"
    spec = ReportSpec(
        facts=[FactSpec("ifrs-full_Assets", "1")],
        relations=[],
        namespaces={**NAMESPACES, "dart": dart},
    )
    assert main([command, str(build(tmp_path / "r.zip", spec))]) == 0
    assert "등록되지 않은 택사노미" in capsys.readouterr().out
