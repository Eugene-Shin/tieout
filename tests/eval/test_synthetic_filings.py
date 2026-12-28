import json
import random
from decimal import Decimal
from pathlib import Path

from eval.synthetic.filings import (
    Kind,
    change_note,
    change_part,
    change_statement,
    change_total_item,
    main,
    report,
    shifted,
)
from tests.kisa_builder import build as build_kisa
from tests.notes_builder import build_notes, paragraph, statement, table, unit
from tests.training.test_build import spec
from tests.xbrl_builder import SEPARATE, FactSpec, RelationSpec, ReportSpec, build
from worker.parsing.kisa import load_disclosures
from worker.parsing.notes import load_notes
from worker.parsing.xbrl import load_report
from worker.verifier.finding import Verdict

INVENTORIES = "ifrs-full_Inventories"
ROLE = "http://example.com/role/D210005"


def _rng() -> random.Random:
    return random.Random(0)  # noqa: S311


def test_shift_keeps_the_reported_digits() -> None:
    for seed in range(50):
        value = shifted(Decimal(1_234_000_000), Decimal(1_000_000), random.Random(seed))  # noqa: S311
        assert value is not None
        assert value % 1_000_000 == 0
        assert Decimal("0.005") < abs(value / 1_234_000_000 - 1) < Decimal("0.51")
    # 한 단위도 바꿀 수 없으면 만들지 않는다.
    assert shifted(Decimal(0), Decimal(1), _rng()) is None


def test_a_changed_item_without_its_total_breaks_the_sum(tmp_path: Path) -> None:
    result = change_total_item(load_report(build(tmp_path / "a.zip", spec())), _rng())
    assert result is not None
    assert result.kind is Kind.TOTAL
    assert result.verdict is Verdict.ERROR
    assert result.before != result.after


def test_a_report_without_a_matching_sum_gives_nothing(tmp_path: Path) -> None:
    broken = load_report(build(tmp_path / "a.zip", spec((1204, 862, 425, 73))))
    prior_only = change_total_item(broken, _rng())
    assert prior_only is not None  # 전기 합계는 맞는다.
    lone = ReportSpec([FactSpec("ifrs-full_Assets", "1")], [])
    assert change_total_item(load_report(build(tmp_path / "b.zip", lone)), _rng()) is None


def _noted(tmp_path: Path) -> tuple[Path, Path]:
    facts = [
        FactSpec(INVENTORIES, value, "0", SEPARATE, period)
        for value, period in (("1234567", "2025-12-31"), ("2345678", "2024-12-31"))
    ]
    xbrl = build(
        tmp_path / "x.zip",
        ReportSpec(
            facts,
            [RelationSpec("ifrs-full_Assets", {INVENTORIES: "1"}, ROLE)],
            roles={ROLE: "[D210005] 재무상태표 - 별도 | Statement"},
            labels={INVENTORIES: "재고자산"},
        ),
    )
    rows = table([("구분", "당기말", "전기말")], ("합계", "1,234,567", "2,345,678"))
    body = build_notes(tmp_path / "b.zip", statement(facts), paragraph("1. 재고자산"), unit(), rows)
    return xbrl, body


def test_a_changed_note_differs_from_the_statement(tmp_path: Path) -> None:
    xbrl, body = _noted(tmp_path)
    result = change_note(load_report(xbrl), load_notes(body), _rng())
    assert result is not None
    assert result.kind is Kind.NOTE
    assert result.verdict is Verdict.POSSIBLE


def test_a_statement_corrected_alone_differs_from_its_note(tmp_path: Path) -> None:
    xbrl, body = _noted(tmp_path)
    result = change_statement(load_report(xbrl), load_notes(body), _rng())
    assert result is not None
    assert result.kind is Kind.STATEMENT
    assert result.verdict is Verdict.POSSIBLE


def test_a_note_amount_not_in_the_statements_is_not_changed(tmp_path: Path) -> None:
    xbrl, _ = _noted(tmp_path)
    rows = table([("구분", "당기말")], ("합계", "7,777,777"))
    body = build_notes(tmp_path / "c.zip", paragraph("1. 재고자산"), unit(), rows)
    assert change_note(load_report(xbrl), load_notes(body), _rng()) is None
    assert change_statement(load_report(xbrl), load_notes(body), _rng()) is None


def test_a_ratio_left_as_before_does_not_match(tmp_path: Path) -> None:
    path = build_kisa(tmp_path / "k.xlsx", [[2025, "회사", 1000, 100, 10.0, 50.0, 5.0, 10.0]])
    (disclosure,) = load_disclosures(path)
    results = change_part(disclosure, _rng())
    assert [result.kind for result in results] == [Kind.RATIO, Kind.RATIO]
    assert all(result.verdict in {Verdict.POSSIBLE, None} for result in results)
    assert any(result.verdict is Verdict.POSSIBLE for result in results)


def test_a_disclosure_that_already_fails_is_not_used(tmp_path: Path) -> None:
    path = build_kisa(tmp_path / "k.xlsx", [[2025, "회사", 1000, 100, 30.0, None, None, None]])
    (disclosure,) = load_disclosures(path)
    assert change_part(disclosure, _rng()) == []


def test_command_writes_rows_and_a_report(tmp_path: Path) -> None:
    for name in ("xbrl", "document"):
        (tmp_path / name).mkdir()
    xbrl, body = _noted(tmp_path)
    xbrl.rename(tmp_path / "xbrl" / "r1_11011.zip")
    body.rename(tmp_path / "document" / "r1.zip")
    build(tmp_path / "xbrl" / "r2_11011.zip", spec())
    sample = [{"corp": f"0000000{n}", "rcept": f"r{n}"} for n in (1, 2, 3)]
    (tmp_path / "sample.json").write_text(json.dumps(sample), encoding="utf-8")
    kisa = build_kisa(tmp_path / "k.xlsx", [[2025, "회사", 1000, 100, 10.0, 50.0, 5.0, 10.0]])
    arguments = ["--sample", str(tmp_path / "sample.json"), "--raw", str(tmp_path)]
    out = tmp_path / "out"
    main([*arguments, "--kisa", str(kisa), "--out", str(out), "--each", "1"])
    rows = [json.loads(line) for line in (out / "rows.jsonl").read_text("utf-8").splitlines()]
    assert {row["kind"] for row in rows} == {str(kind) for kind in Kind}
    assert "| 소계 갱신 누락 | 1 | 1 (100%, 21~100%) |" in (out / "report.md").read_text("utf-8")


def test_report_divides_by_the_size_of_the_error() -> None:
    row = {"kind": "비율 재계산 누락", "rule": "r", "before": "100", "verdict": None}
    text = report([{**row, "after": "102"}, {**row, "after": "150", "verdict": "검토 필요"}])
    assert "| 비율 재계산 누락 | 5% 미만 | 1 | 0 (0%, 0~79%) |" in text
    missed, found = "0 (0%, 0~79%)", "1 (100%, 21~100%)"
    assert f"| 비율 재계산 누락 | 20% 이상 | 1 | {missed} | {missed} | {found} |" in text
