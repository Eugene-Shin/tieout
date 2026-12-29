"""XBRL에서 나온 불일치를 공시 본문과 대조해 확정하는지, 확정하지 않는지 본다."""

from pathlib import Path

import pytest

from tests.body_builder import TableSpec, balance_sheet, build_body, equity_statement
from tests.xbrl_builder import ROOT, SEPARATE, FactSpec, ReportSpec, build
from worker.parsing.body import load_body
from worker.parsing.xbrl import load_report
from worker.verifier.cross_statement import verify_links
from worker.verifier.finding import Cause, Finding, Group, Verdict
from worker.verifier.rule import Tier, load_rules

COMPONENTS = {rule.id: rule for rule in load_rules(ROOT)}["equity-component-balance"]

CAPITAL = "자본금"
COLUMNS = ("자본금", "자본잉여금", "이익잉여금", "자본 합계")
CLOSING = "2025.12.31 (기말자본)"
XBRL = ("1,700", "17,000")


def _verify(tmp_path: Path, *tables: TableSpec, xbrl: tuple[str, str] = XBRL) -> Finding:
    """자본금이 어긋난 별도재무제표. xbrl은 (자본변동표, 재무상태표) 값."""
    left, right = (value.replace(",", "") for value in xbrl)
    facts = [
        FactSpec(
            "ifrs-full_Equity", left, "0", SEPARATE, component="ifrs-full_IssuedCapitalMember"
        ),
        FactSpec("ifrs-full_IssuedCapital", right, "0", SEPARATE),
    ]
    report = load_report(build(tmp_path / "r.zip", ReportSpec(facts, [])))
    body = load_body(build_body(tmp_path / "b.zip", *tables)) if tables else None
    findings = verify_links(report, COMPONENTS, body)
    return next(f for f in findings if f.total_label.startswith(CAPITAL) and f.recalculation)


def _position(*rows: tuple[str, str], unit: str = "원") -> TableSpec:
    return balance_sheet(*((label, value, "1") for label, value in rows), unit=unit)


def test_mismatch_printed_in_the_body_is_an_error(tmp_path: Path) -> None:
    finding = _verify(
        tmp_path,
        equity_statement(COLUMNS, (CLOSING, "1,700", "300", "900", "18,200")),
        _position(("자본금 (주1,22)", "17,000"), ("자본총계", "18,200")),
    )
    assert finding.verdict is Verdict.ERROR
    assert "공시 본문에서도 두 금액이 다름" in finding.reason
    assert (finding.cause, finding.group) == (Cause.AMOUNT, Group.AMOUNT)
    xbrl_and_body = [(e.location.file[-5:], int(e.value)) for e in finding.evidence]
    assert xbrl_and_body == [(".xbrl", 1700), (".xbrl", 17000), ("1.xml", 1700), ("1.xml", 17000)]
    assert finding.evidence[2].label == f"자본변동표 {CLOSING} 자본금"
    assert finding.evidence[3].label == "재무상태표 제 25 기 자본금 (주1,22)"


def test_matching_body_means_only_the_xbrl_is_wrong(tmp_path: Path) -> None:
    finding = _verify(
        tmp_path,
        equity_statement(COLUMNS, (CLOSING, "17,000", "", "", "17,000")),
        _position(("납입자본", "20,000"), ("자본금", "17,000")),
    )
    assert finding.verdict is Verdict.POSSIBLE
    assert "XBRL 값만" in finding.reason
    assert (finding.cause, finding.group) == (Cause.XBRL_VALUE, Group.XBRL)


def test_body_is_required_to_confirm(tmp_path: Path) -> None:
    finding = _verify(tmp_path)
    assert finding.verdict is Verdict.POSSIBLE
    assert "대조하지 않음" in finding.reason
    assert finding.cause is Cause.AMOUNT


def test_body_amount_that_differs_from_xbrl_is_not_confirmed(tmp_path: Path) -> None:
    finding = _verify(
        tmp_path,
        equity_statement(COLUMNS, (CLOSING, "1,600", "", "", "")),
        _position(("자본금", "17,000")),
    )
    assert finding.verdict is Verdict.POSSIBLE
    assert "XBRL 값과 다름" in finding.reason


def test_units_of_the_body_are_respected(tmp_path: Path) -> None:
    finding = _verify(
        tmp_path,
        equity_statement(COLUMNS, (CLOSING, "2", "", "", ""), unit="천원"),
        _position(("자본금", "17"), unit="천원"),
    )
    assert finding.verdict is Verdict.ERROR


def test_column_carrying_another_line_without_its_own_column(tmp_path: Path) -> None:
    # 기타자본 소계를 다른 항목 이름으로 적은 열. 금액이 틀린 것이 아니다.
    finding = _verify(
        tmp_path,
        equity_statement(COLUMNS, (CLOSING, "1,700", "300", "900", "18,200")),
        _position(("자본금", "17,000"), ("기타자본구성요소", "1,700")),
    )
    assert finding.verdict is Verdict.POSSIBLE
    assert "기타자본구성요소" in finding.reason
    assert (finding.cause, finding.group) == (Cause.LABEL, Group.XBRL)


def test_shifted_columns_are_recognised_from_either_statement(tmp_path: Path) -> None:
    # 자본금 열의 금액은 재무상태표에 없지만, 재무상태표의 자본금이 옆 열에 있다.
    finding = _verify(
        tmp_path,
        equity_statement(COLUMNS, (CLOSING, "1,700", "17,000", "300", "18,200")),
        _position(("자본금", "17,000"), ("자본잉여금", "300")),
    )
    assert finding.verdict is Verdict.POSSIBLE
    assert "자본잉여금" in finding.reason


def test_value_copied_from_a_neighbouring_column_is_still_an_error(tmp_path: Path) -> None:
    # 자본잉여금은 제 열에도 바르게 있으므로 열이 밀린 것이 아니다.
    finding = _verify(
        tmp_path,
        equity_statement(COLUMNS, (CLOSING, "1,700", "1,700", "900", "18,200")),
        _position(("자본금", "17,000"), ("자본잉여금", "1,700")),
    )
    assert finding.verdict is Verdict.ERROR


def test_total_lines_are_matched_across_statements(tmp_path: Path) -> None:
    finding = _verify(
        tmp_path,
        equity_statement(COLUMNS, (CLOSING, "1,700", "", "", "1,700")),
        _position(("자본금", "17,000"), ("자본총계", "1,700")),
    )
    assert finding.verdict is Verdict.ERROR


@pytest.mark.parametrize(
    ("movements", "verdict"),
    [
        (("16,000", "500", "500"), Verdict.POSSIBLE),
        (("16,998", "0", ""), Verdict.ERROR),
    ],
)
def test_rounding_built_up_over_the_movements(
    tmp_path: Path, movements: tuple[str, str, str], verdict: Verdict
) -> None:
    # 원 미만을 반올림한 변동 3개를 더하면 1.5원까지 어긋날 수 있다.
    names = ("2025.01.01 (기초자본)", "당기순이익", "배당")
    finding = _verify(
        tmp_path,
        equity_statement(
            COLUMNS,
            ("2024.12.31 (기말자본)", "9", "9", "9", "9"),
            *((name, value, "", "", "") for name, value in zip(names, movements, strict=True)),
            (CLOSING, "17,002", "", "", ""),
        ),
        _position(("자본금", "17,000")),
        xbrl=("17,002", "17,000"),
    )
    assert finding.verdict is verdict
    assert ("반올림" in finding.reason) is (verdict is Verdict.POSSIBLE)


GOOD_EQUITY = equity_statement(COLUMNS, (CLOSING, "1,700", "", "", ""))
GOOD_POSITION = _position(("자본금", "17,000"))


@pytest.mark.parametrize(
    ("tables", "problem"),
    [
        ((GOOD_POSITION,), "자본변동표를 찾지 못함"),
        ((GOOD_EQUITY, balance_sheet(("자본금", "1", "1"), unit="USD")), "단위"),
        ((equity_statement(COLUMNS, ("2024.12.31 (기말자본)", *"1234")), GOOD_POSITION), "행"),
        (
            (equity_statement(("보통주", "우선주"), (CLOSING, "1", "2")), GOOD_POSITION),
            "자본금 항목",
        ),
        ((GOOD_EQUITY, _position(("납입자본", "17,000"))), "자본금 항목"),
        ((GOOD_EQUITY, _position(("자본금", ""))), "금액"),
        ((equity_statement(COLUMNS, (CLOSING, "1,7OO", "", "", "")), GOOD_POSITION), "금액"),
        ((GOOD_EQUITY, balance_sheet(("자본금", "1"), years=(2023,))), "2025-12-31"),
    ],
)
def test_unreadable_body_is_not_confirmed(
    tmp_path: Path, tables: tuple[TableSpec, ...], problem: str
) -> None:
    finding = _verify(tmp_path, *tables)
    assert finding.verdict is Verdict.POSSIBLE
    assert "본문에서 확인하지 못함" in finding.reason
    assert problem in finding.reason


def test_repeated_equal_rows_are_one_amount(tmp_path: Path) -> None:
    finding = _verify(tmp_path, GOOD_EQUITY, _position(("자본금", "17,000"), ("자본금", "17,000")))
    assert finding.verdict is Verdict.ERROR


@pytest.mark.parametrize(
    ("subtotal", "verdict"), [("16,000", Verdict.ERROR), ("1,700", Verdict.POSSIBLE)]
)
def test_same_name_on_total_and_subtotal(tmp_path: Path, subtotal: str, verdict: Verdict) -> None:
    # 이익잉여금(결손금) 아래에 이익잉여금이 다시 나오는 식. 어느 행과도 다를 때만 확정한다.
    finding = _verify(
        tmp_path, GOOD_EQUITY, _position(("자본금", "17,000"), ("자본금(보통주)", subtotal))
    )
    assert finding.verdict is verdict


@pytest.mark.parametrize(
    ("columns", "values"),
    [
        (("자본금", "우선주자본금"), ("1,700", "15,300")),
        (("자본금", "우선주자본금", "신종자본"), ("1,700", "15,000", "300")),
    ],
)
def test_item_split_over_several_columns(
    tmp_path: Path, columns: tuple[str, ...], values: tuple[str, ...]
) -> None:
    # 재무상태표에는 한 줄로, 자본변동표에는 여러 열로 나눠 적은 항목.
    finding = _verify(
        tmp_path, equity_statement(columns, (CLOSING, *values)), _position(("자본금", "17,000"))
    )
    assert finding.verdict is Verdict.POSSIBLE
    assert "우선주자본금" in finding.reason
    assert finding.cause is Cause.COVERAGE


@pytest.mark.parametrize(
    ("label", "amount", "verdict"),
    [
        ("합병소급적용", "15,300", Verdict.POSSIBLE),
        ("재작성으로 인한 조정", "15,300", Verdict.POSSIBLE),
        ("회계 정책의 변경", "15,300", Verdict.POSSIBLE),
        ("전기오류의 수정", "15,300", Verdict.POSSIBLE),
        ("유상증자", "15,300", Verdict.ERROR),
        ("합병소급적용", "15,200", Verdict.ERROR),
        ("합병소급적용", "(15,300)", Verdict.ERROR),
        ("합병소급적용", "", Verdict.ERROR),
    ],
)
def test_adjustment_written_in_another_period_explains_the_difference(
    tmp_path: Path, label: str, amount: str, verdict: Verdict
) -> None:
    # 재무상태표만 소급 적용한 금액으로 다시 적고, 조정은 자본변동표의 다음 기간에 적은 공시.
    equity = equity_statement(
        ("자본금",),
        ("2025.01.01 (기초자본)", "1,700"),
        (CLOSING, "1,700"),
        ("2026.01.01 (기초자본)", "1,700"),
        (label, amount),
        ("2026.12.31 (기말자본)", "17,000"),
    )
    finding = _verify(tmp_path, equity, _position(("자본금", "17,000")))
    assert finding.verdict is verdict
    assert (label in finding.reason) is (verdict is Verdict.POSSIBLE)


def test_adjustment_already_carried_forward_does_not_explain_the_difference(
    tmp_path: Path,
) -> None:
    equity = equity_statement(
        ("자본금",),
        ("2024.01.01 (기초자본)", "1,700"),
        ("합병소급적용", "15,300"),
        ("2024.12.31 (기말자본)", "17,000"),
        ("2025.01.01 (기초자본)", "17,000"),
        ("합병소급적용", "15,300"),
        (CLOSING, "1,700"),
    )
    finding = _verify(tmp_path, equity, _position(("자본금", "17,000")))
    assert finding.verdict is Verdict.ERROR


def test_difference_equal_to_a_line_shown_in_both_is_not_a_split(tmp_path: Path) -> None:
    finding = _verify(
        tmp_path,
        equity_statement(("자본금", "자본잉여금"), (CLOSING, "1,700", "15,300")),
        _position(("자본금", "17,000"), ("자본잉여금", "15,300")),
    )
    assert finding.verdict is Verdict.ERROR


@pytest.mark.parametrize("column", ["미처분이익잉여금(미처리결손금)", "연결이익잉여금"])
def test_other_names_of_retained_earnings(tmp_path: Path, column: str) -> None:
    facts = [
        FactSpec(
            "ifrs-full_Equity", "912", "0", SEPARATE, component="ifrs-full_RetainedEarningsMember"
        ),
        FactSpec("ifrs-full_RetainedEarnings", "812", "0", SEPARATE),
    ]
    report = load_report(build(tmp_path / "r.zip", ReportSpec(facts, [])))
    path = build_body(
        tmp_path / "b.zip",
        equity_statement((column,), (CLOSING, "912")),
        _position(("이익잉여금(결손금)", "812")),
    )
    (finding,) = (f for f in verify_links(report, COMPONENTS, load_body(path)) if f.recalculation)
    assert finding.verdict is Verdict.ERROR


def test_explained_difference_stays_unconfirmed(tmp_path: Path) -> None:
    # XBRL에서 부호만 다르다고 이미 설명된 차이는 본문도 같다고 오류로 올리지 않는다.
    finding = _verify(
        tmp_path,
        equity_statement(COLUMNS, (CLOSING, "(17,000)", "", "", "")),
        _position(("자본금", "17,000")),
        xbrl=("-17,000", "17,000"),
    )
    assert finding.verdict is Verdict.POSSIBLE
    assert finding.cause is Cause.SIGN
    assert "공시 본문에도 부호가 반대로 적혀 있음" in finding.reason
    assert "두 금액이 다름" not in finding.reason


def test_lower_tier_is_not_raised_by_the_body(tmp_path: Path) -> None:
    facts = [
        FactSpec(
            "ifrs-full_Equity", "1700", "0", SEPARATE, component="ifrs-full_IssuedCapitalMember"
        ),
        FactSpec("ifrs-full_IssuedCapital", "17000", "0", SEPARATE),
    ]
    report = load_report(build(tmp_path / "r.zip", ReportSpec(facts, [])))
    body = load_body(build_body(tmp_path / "b.zip", GOOD_EQUITY, GOOD_POSITION))
    rule = COMPONENTS.model_copy(update={"tier": Tier.C})
    (finding,) = (f for f in verify_links(report, rule, body) if f.recalculation)
    assert finding.verdict is Verdict.POSSIBLE
    assert "공시 본문에서도" in finding.reason
    assert finding.cause is Cause.AMOUNT
