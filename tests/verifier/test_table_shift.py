import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from tests.statements_builder import INSTANT, Tagged, audited, build_filing, tagged
from tests.xbrl_builder import ROOT
from worker.parsing.audited import load_audited
from worker.parsing.statements import load_statements
from worker.summary import issues
from worker.verifier.audited_amount import verify_audited_amounts
from worker.verifier.finding import Cause, Finding, Verdict
from worker.verifier.rule import load_rules
from worker.verifier.table_shift import verify_statement_scopes, verify_statement_units

type Row = tuple[str, str, str]
RULES = {rule.id: rule for rule in load_rules(ROOT)}
UNIT, SCOPE = RULES["statement-unit"], RULES["statement-scope"]
AMOUNT = RULES["audited-statement-amount"]
OK, POSSIBLE, REVIEW, ERROR, UNKNOWN = (
    Verdict.CONSISTENT,
    Verdict.POSSIBLE,
    Verdict.REVIEW,
    Verdict.ERROR,
    Verdict.NOT_VERIFIABLE,
)
ASSETS: list[Row] = [
    ("유동자산", "610,250", "512,340"),
    ("비유동자산", "289,120", "187,430"),
    ("자산총계", "899,370", "699,770"),
]
SEPARATE: list[Row] = [
    ("유동자산", "410,150", "312,240"),
    ("비유동자산", "356,780", "265,430"),
    ("자산총계", "766,930", "577,670"),
]


def _filing(
    tmp_path: Path,
    printed: Sequence[Sequence[str]],
    report: Sequence[Sequence[str]],
    printed_unit: str = "원",
    audited_unit: str = "원",
    consolidated: Sequence[Sequence[str]] = (),
) -> Path:
    rows = [Tagged(label, f"dart_{i}", amounts) for i, (label, *amounts) in enumerate(printed)]
    group = tagged("BS_S", *rows, terms=INSTANT, unit_name=printed_unit)
    audit = audited("재무상태표", *((r[0], "", *r[1:]) for r in report), unit_name=audited_unit)
    other = audited("재무상태표", *((r[0], "", *r[1:]) for r in consolidated))
    return build_filing(
        tmp_path / "f.zip", group, separate=[audit], consolidated=[other] if consolidated else ()
    )


def _units(path: Path) -> tuple[Finding, ...]:
    return verify_statement_units(UNIT, load_statements(path), load_audited(path))


def _scopes(path: Path) -> tuple[Finding, ...]:
    return verify_statement_scopes(SCOPE, load_statements(path), load_audited(path))


def _amounts(path: Path) -> tuple[Finding, ...]:
    return verify_audited_amounts(AMOUNT, load_statements(path), load_audited(path))


def _times(amount: str, scale: int) -> str:
    return f"{int(amount.replace(',', '')) * scale:,}"


@pytest.mark.parametrize("case", ["valid", "violation"])
def test_unit_rule_cases(tmp_path: Path, case: str) -> None:
    found = json.loads((ROOT / getattr(UNIT.tests, case)).read_text(encoding="utf-8"))
    path = _filing(tmp_path, found["printed"], found["audited"], found["printed_unit"])
    findings = _units(path)
    assert [[f.total_label, str(f.period), f.verdict] for f in findings] == found["expected"]


def test_unit_finding_shows_every_affected_line(tmp_path: Path) -> None:
    current, _ = _units(_filing(tmp_path, ASSETS, ASSETS, "천원"))
    assert current.cause is Cause.UNIT
    assert "비교한 3줄 중 3줄이 감사보고서 금액의 1,000배임" in current.reason
    assert [e.label for e in current.evidence] == [
        "유동자산",
        "감사보고서 유동자산",
        "비유동자산",
        "자산총계",
    ]
    assert current.recalculation is not None
    assert current.recalculation.expression == "감사보고서 유동자산 = 610,250"
    assert current.recalculation.difference == 610_250_000 - 610_250


def test_amounts_printed_in_thousands_but_labelled_won(tmp_path: Path) -> None:
    """감사보고서가 원이고 본문은 천원으로 줄인 숫자인데 단위를 원으로 적었다."""
    report = [(name, _times(a, 1000), _times(b, 1000)) for name, a, b in ASSETS]
    current, _ = _units(_filing(tmp_path, ASSETS, report))
    assert "감사보고서 금액의 1,000분의 1임" in current.reason


def test_same_amounts_in_different_units_agree(tmp_path: Path) -> None:
    report = [(name, _times(a, 1000), _times(b, 1000)) for name, a, b in ASSETS]
    assert [f.verdict for f in _units(_filing(tmp_path, ASSETS, report, "천원"))] == [OK, OK]


def test_a_few_scaled_lines_are_not_the_whole_table(tmp_path: Path) -> None:
    others = [(f"항목{i}", f"{i}12,345", f"{i}54,321") for i in range(1, 4)]
    wrong = [(name, _times(a, 1000), b) for name, a, b in ASSETS]
    found = _units(_filing(tmp_path, [*wrong, *others], [*ASSETS, *others]))
    assert [f.verdict for f in found] == [OK, OK]


def test_too_few_lines_cannot_tell_the_unit(tmp_path: Path) -> None:
    found = _units(_filing(tmp_path, ASSETS[:2], ASSETS[:2], "천원"))
    assert [f.verdict for f in found] == [UNKNOWN, UNKNOWN]
    assert found[1].reason == "전기에 가릴 수 있는 줄이 3개보다 적음"


def test_earnings_per_share_do_not_count(tmp_path: Path) -> None:
    shares = [(f"{kind}주당이익", "1,234", "2,345") for kind in ("기본", "희석", "보통")]
    found = _units(_filing(tmp_path, shares, shares))
    assert [f.verdict for f in found] == [UNKNOWN, UNKNOWN]


def test_profit_of_the_owners_counts(tmp_path: Path) -> None:
    rows = [("지배주주당기순이익", "610,250", "512,340"), *ASSETS[1:]]
    found = _units(_filing(tmp_path, rows, rows, "천원"))
    assert [f.verdict for f in found] == [POSSIBLE, POSSIBLE]


def test_missing_document_is_not_verifiable() -> None:
    (found,) = verify_statement_units(UNIT, None, None)
    assert found.verdict is UNKNOWN


def test_lines_of_a_shifted_table_are_folded_into_one(tmp_path: Path) -> None:
    path = _filing(tmp_path, ASSETS, ASSETS, "천원")
    found = _amounts(path)
    assert [(f.total_label, f.verdict, f.cause) for f in found] == [
        ("표 전체", REVIEW, Cause.UNIT),
        ("표 전체", REVIEW, Cause.UNIT),
    ]
    # 두 규칙의 지적은 화면에서 한 건이 된다.
    (issue,) = issues([*found, *_units(path)])
    assert issue[0].verdict is POSSIBLE


def test_folding_keeps_the_confirmed_verdict_and_other_lines(tmp_path: Path) -> None:
    """당기만 단위가 틀렸고, 전기에는 금액이 따로 틀린 줄이 있다."""
    printed = [(name, _times(a, 1000), b) for name, a, b in ASSETS]
    printed[2] = (*printed[2][:2], "699,000")
    found = _amounts(
        _filing(
            tmp_path, [*printed, ("현금", "1,234,000", "321")], [*ASSETS, ("현금", "1,234", "321")]
        )
    )
    bad = [(f.total_label, f.verdict, f.cause) for f in found if f.cause]
    assert bad == [("자산총계", REVIEW, Cause.COVERAGE), ("표 전체", ERROR, Cause.UNIT)]


# ── 연결·별도 ─────────────────────────────────────────────


@pytest.mark.parametrize("case", ["valid", "violation"])
def test_scope_rule_cases(tmp_path: Path, case: str) -> None:
    found = json.loads((ROOT / getattr(SCOPE.tests, case)).read_text(encoding="utf-8"))
    path = _filing(
        tmp_path, found["printed"], found["separate"], consolidated=found["consolidated"]
    )
    findings = _scopes(path)
    assert [[f.total_label, str(f.period), f.verdict] for f in findings] == found["expected"]


def test_scope_finding_explains_the_swap(tmp_path: Path) -> None:
    current, _ = _scopes(_filing(tmp_path, ASSETS, SEPARATE, consolidated=ASSETS))
    assert current.cause is Cause.SCOPE
    assert "다른 3줄 중 3줄이 연결 감사보고서의 금액과 같음" in current.reason


def test_scope_needs_both_audit_reports(tmp_path: Path) -> None:
    (found,) = _scopes(_filing(tmp_path, SEPARATE, SEPARATE))
    assert (found.verdict, found.reason) == (
        UNKNOWN,
        "연결 감사보고서의 같은 표가 없어 가릴 수 없음",
    )
    (missing,) = verify_statement_scopes(SCOPE, None, None)
    assert missing.verdict is UNKNOWN


def test_identical_statements_are_not_a_swap(tmp_path: Path) -> None:
    """종속기업이 작아 연결과 별도가 같은 회사가 있다. 이름이 겹치거나 빈칸인 줄도 세지 않는다."""
    extra = [("현금", "1,000", "900"), ("현금", "1,000", "900"), ("선급금", "1,000", "900")]
    blank = [("현금", "7,000", "6,900"), ("현금", "7,000", "6,900"), ("선급금", "", "0")]
    path = _filing(tmp_path, [*ASSETS, *extra], [*ASSETS, *extra], consolidated=[*ASSETS, *blank])
    assert [f.verdict for f in _scopes(path)] == [UNKNOWN, UNKNOWN]


def test_swapped_table_is_folded_into_one(tmp_path: Path) -> None:
    path = _filing(tmp_path, ASSETS, SEPARATE, consolidated=ASSETS)
    found = _amounts(path)
    assert [(f.total_label, f.verdict, f.cause) for f in found] == [
        ("표 전체", REVIEW, Cause.SCOPE),
        ("표 전체", REVIEW, Cause.SCOPE),
    ]
    (issue,) = issues([*found, *_scopes(path)])
    assert issue[0].verdict is POSSIBLE


def test_one_line_from_the_other_scope_only_names_the_cause(tmp_path: Path) -> None:
    printed = [SEPARATE[0], ("비유동자산", "289,120", "265,430"), SEPARATE[2]]
    path = _filing(tmp_path, printed, SEPARATE, consolidated=ASSETS)
    (bad,) = [f for f in _amounts(path) if f.cause]
    assert (bad.total_label, bad.verdict, bad.cause) == ("비유동자산", ERROR, Cause.SCOPE)
    assert bad.reason.endswith("연결 감사보고서의 같은 항목 금액과 같음")
    assert [f.verdict for f in _scopes(path)] == [UNKNOWN, OK]


def test_a_line_moved_within_the_table_is_not_the_other_scope(tmp_path: Path) -> None:
    """연결 금액과 같아도 제 감사보고서의 다른 줄에 있는 금액이면 줄이 밀린 것이다."""
    printed = [SEPARATE[0], ("비유동자산", "289,120", "265,430"), SEPARATE[2]]
    report = [*SEPARATE, ("선급금", "", "500"), ("투자부동산", "289,120", "1,000")]
    path = _filing(tmp_path, printed, report, consolidated=ASSETS)
    assert all(f.cause is not Cause.SCOPE for f in _amounts(path))
