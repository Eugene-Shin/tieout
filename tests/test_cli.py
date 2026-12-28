from pathlib import Path

import pytest

from tests.body_builder import balance_sheet, build_body, equity_statement
from tests.notes_builder import build_notes, paragraph, statement, table, unit
from tests.xbrl_builder import SEPARATE, FactSpec, RelationSpec, ReportSpec, build, load_case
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


def test_verify_compares_with_the_body(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    facts = [
        FactSpec(
            "ifrs-full_Equity", "17", "0", SEPARATE, component="ifrs-full_IssuedCapitalMember"
        ),
        FactSpec("ifrs-full_IssuedCapital", "170", "0", SEPARATE),
    ]
    path = build(tmp_path / "r.zip", ReportSpec(facts, []))
    body = build_body(
        tmp_path / "b.zip",
        equity_statement(("자본금",), ("2025.12.31 (기말자본)", "17")),
        balance_sheet(("자본금", "170", "170")),
    )
    assert main(["verify", str(path)]) == 0
    assert "공시 본문과 대조하지 않음" in capsys.readouterr().out
    assert main(["verify", str(path), "--body", str(body)]) == 1
    out = capsys.readouterr().out
    assert "공시 본문에서도 두 금액이 다름" in out
    assert "본문: 20260318000001.xml" in out


def test_verify_compares_with_the_notes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    item, role = "ifrs-full_Inventories", "http://example.com/role/D210005"
    facts = [
        FactSpec(item, "900000", "0", SEPARATE),
        FactSpec(item, "700000", "0", SEPARATE, "2024-12-31"),
    ]
    spec = ReportSpec(
        facts,
        [RelationSpec("ifrs-full_Assets", {item: "1"}, role)],
        roles={role: "재무상태표 - 별도"},
        labels={item: "재고자산"},
    )
    path = build(tmp_path / "r.zip", spec)
    grid = table([("구분", "당기말", "전기말")], ("합계", "990,000", "700,000"))
    blocks = (statement(facts), paragraph("1. 재고자산"), unit(), grid)
    body = build_notes(tmp_path / "b.zip", *blocks)
    main(["verify", str(path)])
    assert "공시 본문이 없어 주석을 읽지 않음" in capsys.readouterr().out
    main(["verify", str(path), "--body", str(body)])
    out = capsys.readouterr().out
    assert "[불일치 가능성] 재고자산" in out
    assert "주석 1 합계 / 당기말 = 990,000" in out
