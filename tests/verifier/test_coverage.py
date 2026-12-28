from pathlib import Path

import pytest

from tests.statements_builder import INSTANT, Tagged, audited, build_filing, tagged
from tests.xbrl_builder import ROOT
from worker.parsing.audited import load_audited
from worker.parsing.statements import load_statements
from worker.verifier.audited_amount import verify_audited_amounts
from worker.verifier.coverage import CoverageTables
from worker.verifier.finding import Finding, Verdict
from worker.verifier.grouping import Group
from worker.verifier.rule import load_rules

PARTS = [("1,000", "2,000"), ("2,000", "3,000"), ("3,000", "1,500"), ("4,000", "2,500")]


def _open(tmp_path: Path, amounts: tuple[str, str]) -> tuple[CoverageTables, tuple[Finding, ...]]:
    """본문의 기타부채를 감사보고서가 네 줄로 나누어 적은 공시."""
    rows = [Tagged("유동부채", "", ("", "")), Tagged("기타부채", "dart_Other", amounts)]
    names = ("기타부채", "선수금", "예수금", "미지급비용")
    report = [(name, "", *pair) for name, pair in zip(names, PARTS, strict=True)]
    path = build_filing(
        tmp_path / "f.zip",
        tagged("BS_S", *rows, terms=INSTANT),
        separate=[audited("재무상태표", *report)],
    )
    (rule,) = [r for r in load_rules(ROOT) if r.id == "audited-statement-amount"]
    source = load_statements(path), load_audited(path)
    return CoverageTables(rule, *source), verify_audited_amounts(rule, *source)


def test_table_of_a_line_without_a_small_group(tmp_path: Path) -> None:
    tables, findings = _open(tmp_path, ("10,000", "9,000"))
    assert [(f.verdict, f.coverage) for f in findings] == [(Verdict.REVIEW, None)] * 2
    found = tables.of(findings[0])
    assert found is not None
    assert [line.label for line in found.table.printed] == ["기타부채"]
    assert [int(line.values[1]) for line in found.table.audited] == [2000, 3000, 1500, 2500]
    assert not found.table.is_searched
    group = found.table.chosen([0], [0, 1, 2, 3])
    assert group == Group((0,), (0, 1, 2, 3))
    coverage = found.coverage(group)
    assert coverage.note.startswith("본문의 기타부채 = 감사보고서의 기타부채 + 선수금 + 예수금")
    assert [int(e.value) for e in coverage.evidence] == [10000, 1000, 2000, 3000, 4000]
    assert found.table.chosen([0], [0, 1]) is None


@pytest.mark.parametrize("amounts", [("1,000", "2,000"), ("3,000", "5,000"), ("1,000", "9,000")])
def test_settled_or_explained_lines_are_not_asked(tmp_path: Path, amounts: tuple[str, str]) -> None:
    """차례로 일치, 코드가 묶음을 찾은 "검토 필요", 오류."""
    tables, findings = _open(tmp_path, amounts)
    assert all(tables.of(f) is None for f in findings)
