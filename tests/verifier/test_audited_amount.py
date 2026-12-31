import json
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path

import pytest

from tests.statements_builder import DURATION, INSTANT, Tagged, audited, build_filing, tagged
from tests.xbrl_builder import ROOT
from worker.parsing.audited import YEARS, load_audited
from worker.parsing.model import Scope
from worker.parsing.statements import load_statements
from worker.verifier.audited_amount import unlinked_rows, verify_audited_amounts, verify_linked
from worker.verifier.audited_table import Table, compared_tables
from worker.verifier.finding import Cause, Coverage, Finding, Verdict
from worker.verifier.rule import Rule, load_rules

type Row = tuple[str, str, str]
CURRENT, PRIOR = "2025-12-31", "2024-12-31"
OK, DIFFERENT, REVIEW, UNKNOWN = (
    Verdict.CONSISTENT,
    Verdict.ERROR,
    Verdict.REVIEW,
    Verdict.NOT_VERIFIABLE,
)
CASH: Row = ("현금", "300", "200")


@pytest.fixture
def rule() -> Rule:
    (found,) = [r for r in load_rules(ROOT) if r.id == "audited-statement-amount"]
    return found


def _verify(
    tmp_path: Path,
    rule: Rule,
    printed: Sequence[Row],
    report: Sequence[Row],
    *,
    code: str = "BS_S",
    unit_name: str = "원",
) -> tuple[Finding, ...]:
    title = {"BS_S": "재무상태표", "IS_S": "손익계산서", "CF_S": "현금흐름표"}[code]
    rows = [Tagged(label, f"dart_{i}", amounts) for i, (label, *amounts) in enumerate(printed)]
    group = tagged(code, *rows, terms=INSTANT if code == "BS_S" else DURATION)
    audit = audited(title, *((r[0], "", *r[1:]) for r in report), unit_name=unit_name)
    path = build_filing(tmp_path / "f.zip", group, separate=[audit])
    return verify_audited_amounts(rule, load_statements(path), load_audited(path))


def _brief(findings: Sequence[Finding]) -> list[tuple[str, str, Verdict]]:
    return [(f.total_label, str(f.period and f.period.end), f.verdict) for f in findings]


@pytest.mark.parametrize("case", ["valid", "violation"])
def test_rule_cases(tmp_path: Path, rule: Rule, case: str) -> None:
    found = json.loads((ROOT / getattr(rule.tests, case)).read_text(encoding="utf-8"))
    findings = _verify(tmp_path, rule, found["printed"], found["audited"])
    assert [[f.total_label, str(f.period), f.verdict.value] for f in findings] == found["expected"]


def test_mismatch_points_at_both_documents(tmp_path: Path, rule: Rule) -> None:
    found = _verify(
        tmp_path,
        rule,
        [("자산총계", "1,000", "900")],
        [("자 산 총 계", "1,000", "2,000,000")],
    )
    assert _brief(found) == [("자산총계", CURRENT, OK), ("자산총계", PRIOR, DIFFERENT)]
    assert "다른 기간에는 감사보고서와 맞는데 이 기간에는 다름" in found[1].reason
    assert [e.location.file for e in found[1].evidence] == [
        "20260318000001.xml",
        "20260318000001_00760.xml",
    ]


@pytest.mark.parametrize(
    "label",
    [
        "Ⅰ. 유동자산",
        "(1) 유동자산",
        "가. 유동자산(주석 3)",
        "① 유 동 자 산",
        "연결유동자산",
        "1.유동자산",
    ],
)
def test_decorated_names(tmp_path: Path, rule: Rule, label: str) -> None:
    found = _verify(tmp_path, rule, [("유동자산", "10,000", "9,000")], [(label, "10,000", "7,000")])
    assert _brief(found)[1] == ("유동자산", PRIOR, DIFFERENT)


def test_differently_named_line_with_the_same_amounts(tmp_path: Path, rule: Rule) -> None:
    found = _verify(
        tmp_path, rule, [("매입채무", "1,000", "900")], [("외상매입금", "1,000", "900")]
    )
    assert [f.verdict for f in found] == [OK, OK]


def test_line_that_cannot_be_paired(tmp_path: Path, rule: Rule) -> None:
    found = _verify(tmp_path, rule, [("매입채무", "10,000", "0")], [("외상매입금", "1", "9,000")])
    assert _brief(found) == [("매입채무", "None", UNKNOWN)]
    assert found[0].reason == "감사보고서에서 같은 항목을 찾지 못함"


def test_same_amounts_on_two_lines_are_not_paired(tmp_path: Path, rule: Rule) -> None:
    report = [("가지급금", "10", "9"), ("미수금", "10", "9")]
    found = _verify(tmp_path, rule, [("매입채무", "10", "9")], report)
    assert found[0].verdict is UNKNOWN


def test_different_in_both_years_may_be_a_different_scope(tmp_path: Path, rule: Rule) -> None:
    found = _verify(
        tmp_path, rule, [("유형자산", "10,000", "9,000")], [("유형자산", "8,000", "7,000")]
    )
    assert [f.verdict for f in found] == [REVIEW, REVIEW]
    assert "담은 범위가 다를 수 있음" in found[0].reason
    assert found[0].cause is Cause.COVERAGE


def test_repeated_name_that_differs_in_both_years_is_not_identified(
    tmp_path: Path, rule: Rule
) -> None:
    printed = [("리스부채", "10,000", "9,000"), CASH, ("리스부채", "500", "400")]
    report = [("리스부채", "10,000", "9,000"), CASH, ("리스부채", "7,000", "6,000")]
    found = _verify(tmp_path, rule, printed, report)
    assert [f.verdict for f in found] == [OK, OK, OK, OK, UNKNOWN]


def test_repeated_name_is_paired_with_the_line_of_the_same_amounts(
    tmp_path: Path, rule: Rule
) -> None:
    """앞의 리스부채가 감사보고서에서 다른 이름이면 순서만으로는 엉뚱한 줄과 짝이 된다."""
    printed = [("리스부채", "10,000", "9,000")]
    report = [("리스부채", "7,000", "6,000"), CASH, ("리스부채", "10,000", "9,000")]
    assert [f.verdict for f in _verify(tmp_path, rule, printed, report)] == [OK, OK]


def test_amounts_of_a_line_already_paired_are_not_a_swapped_name(
    tmp_path: Path, rule: Rule
) -> None:
    """귀속 표에는 같은 이름이 여러 번 나온다. 다른 줄이 제 짝과 맞으면 이름이 바뀐 것이 아니다."""
    printed = [("비지배지분", "500", "400"), CASH, ("계속영업이익", "10,000", "9,000")]
    report = [
        ("비지배지분 귀속 당기순이익", "500", "400"),
        CASH,
        ("계속영업이익", "500", "400"),
        ("계속영업 총포괄손익", "10,000", "9,000"),
    ]
    found = _verify(tmp_path, rule, printed, report)
    # 비지배지분은 금액이 같은 줄이 둘이라 고르지 않는다.
    assert [f.verdict for f in found] == [UNKNOWN, OK, OK, OK, OK]


def test_attribution_line_is_paired_by_its_name_when_amounts_repeat(
    tmp_path: Path, rule: Rule
) -> None:
    """비지배지분이 없으면 총포괄손익과 지배기업 소유주지분의 금액이 같다."""
    owners = "지배기업의 소유주지분"
    printed = [("총포괄손익", "5,000", "4,000"), (owners, "5,000", "4,000")]
    report = [("총포괄손익", "5,000", "4,000"), (owners, "700", "600"), (owners, "5,000", "4,000")]
    assert {f.verdict for f in _verify(tmp_path, rule, printed, report)} == {OK}


def test_net_line_named_like_its_gross_line(tmp_path: Path, rule: Rule) -> None:
    """괄호를 떼면 순액 줄과 총액 줄의 이름이 같다. 총액 줄이 제 짝과 맞으면 바뀐 이름이 아니다."""
    printed = [("금융수익(비용)", "(7,000)", "(4,000)"), ("금융수익", "2,000", "3,000")]
    report = [("금융손익", "(7,000)", "(4,000)"), ("금융수익", "2,000", "3,000")]
    assert [f.verdict for f in _verify(tmp_path, rule, printed, report)] == [OK, OK, OK, OK]


def test_similar_line_that_belongs_to_the_audited_line(tmp_path: Path, rule: Rule) -> None:
    """영업활동과 투자활동에 비슷한 이름이 있다. 제 짝이 본문에 따로 있으면 바뀐 이름이 아니다."""
    printed = [("기타유동채권의 감소(증가)", "(3,600)", "1,200"), CASH]
    printed += [("매출채권 및 기타유동채권의 감소(증가)", "7,000", "5,000")]
    report = [("기타유동채권의 증감", "(3,600)", "1,200"), CASH]
    report += [("기타유동채권의 감소", "7,000", "5,000")]
    assert {f.verdict for f in _verify(tmp_path, rule, printed, report, code="CF_S")} == {OK}


def test_attribution_lines_that_agree_in_one_year(tmp_path: Path, rule: Rule) -> None:
    """당기순이익과 총포괄손익의 귀속 줄이 한 기간만 같아도 금액이 모두 맞는 줄과 짝짓는다."""
    owners, share = "지배회사지분손익", "비지배지분손익"
    net, total = ("5,000", "4,000"), ("3,000", "4,000")
    printed = [("지배기업지분순이익", "10", "20"), (share, *net), ("총포괄이익의 귀속", "", "")]
    printed += [(owners, "30", "40"), (share, *total)]
    report = [(owners, "10", "20"), (share, *net), (owners, "30", "40"), (share, *total)]
    assert {f.verdict for f in _verify(tmp_path, rule, printed, report)} == {OK}


def test_line_of_another_attribution_that_agrees_in_one_year(tmp_path: Path, rule: Rule) -> None:
    """총포괄손익 쪽의 이름이 같은 줄이 아니라, 앞뒤 줄까지 맞는 순이익 쪽의 줄과 비교한다."""
    comprehensive = [
        ("지배기업소유주지분", "934,000", "278,000"),
        ("비지배지분", "546,000", "409,000"),
    ]
    printed = [("지배기업소유주지분", "939,000", "321,000"), ("비지배지분", "549,000", "409,000")]
    report = [
        ("지배회사지분순손익", "939,000", "321,000"),
        ("비지배지분손익", "549,000", "409,000"),
    ]
    found = _verify(
        tmp_path,
        rule,
        [*printed, ("기타포괄손익", "-8,000", "-43,000"), *comprehensive],
        [*report, ("세후기타포괄손익", "-8,000", "-43,000"), *comprehensive],
        code="IS_S",
    )
    assert [f.verdict for f in found] == [OK] * 10


def test_total_that_differs_from_its_only_part_is_still_reported(
    tmp_path: Path, rule: Rule
) -> None:
    """바로 아래 줄에 맞는 금액이 있어도 앞뒤 줄이 모두 맞지 않으면 이름이 같은 줄과 비교한다."""
    whole = ("총포괄손익", "1,325,000", "390,000")
    printed = [("당기순이익", "830,000", "218,000"), ("기타포괄손익", "495,000", "172,000"), whole]
    report = [
        ("당기순이익", "830,000", "218,000"),
        ("기타포괄손익", "495,000", "127,000"),
        ("재분류되지 않는 항목", "495,000", "172,000"),
        whole,
    ]
    found = _verify(tmp_path, rule, printed, report, code="IS_S")
    assert ("기타포괄손익", PRIOR, DIFFERENT) in _brief(found)


def test_line_that_joins_two_printed_lines_with_amounts_cut_off(tmp_path: Path, rule: Rule) -> None:
    """감사보고서가 전입과 환입을 한 줄로 적고 백만원 아래를 버린 경우."""
    printed = [
        ("당기순이익", "9,000,000,000", "8,000,000,000"),
        ("대손충당금전입액", "321,063,419", "0"),
        ("대손충당금환입액", "0", "(123,517,533)"),
    ]
    report = [("당기순이익", "9,000", "8,000"), ("대손충당금전입(환입)액", "321", "(123)")]
    found = _verify(tmp_path, rule, printed, report, unit_name="백만원")[2:]
    assert [f.verdict for f in found] == [OK, REVIEW, UNKNOWN]
    assert "대손충당금환입액 금액과 같아" in found[1].reason


def test_gain_or_loss_names_of_the_same_item_are_not_swapped(tmp_path: Path, rule: Rule) -> None:
    """이익(손실)과 손실은 같은 항목의 다른 이름이라, 전체와 비지배지분 몫이 바뀐 것이 아니다."""
    loss, minority = ("(5,700)", "(1,400)"), ("(300)", "500")
    total: list[Row] = [("계속영업이익", "(7,900)", "1,800")]
    owners: list[Row] = [
        ("당기순이익", "(13,600)", "400"),
        ("지배기업소유주지분", "(11,700)", "300"),
        ("비지배지분", "(1,900)", "100"),
        ("계속영업이익", "(1,600)", "(400)"),
    ]
    names = ("당기순손실", "지배주주", "비지배주주", "계속영업손실")
    renamed = [(name, *row[1:]) for name, row in zip(names, owners, strict=True)]
    found = _verify(
        tmp_path,
        rule,
        [*total, ("중단영업이익(손실)", *loss), *owners, ("중단영업손익", *minority)],
        [*total, ("중단영업손실", *loss), *renamed, ("중단영업이익(손실)", *minority)],
    )
    assert {f.verdict for f in found} == {OK}


def test_different_names_for_the_same_amounts_are_not_swapped(tmp_path: Path, rule: Rule) -> None:
    """감사보고서가 기타불입자본과 기타자본구성요소로 나눠 부르면 같은 이름이 다른 항목이다."""
    printed = [("기타자본구성요소", "5,000", "4,000"), ("기타포괄손익누계액", "700", "600")]
    report = [("기타불입자본", "5,000", "4,000"), ("기타자본구성요소", "700", "600")]
    assert {f.verdict for f in _verify(tmp_path, rule, printed, report)} == {OK}


def test_line_without_any_printed_amount(tmp_path: Path, rule: Rule) -> None:
    """금액을 아래 줄에만 적은 제목 줄은 비교할 금액이 없다."""
    printed = [("당기순이익의 귀속", "", ""), CASH]
    report = [("당기순이익의 귀속", "9,000", "8,000"), CASH]
    found = _verify(tmp_path, rule, printed, report)
    assert found[0].verdict is UNKNOWN
    assert found[0].reason == "보고서 본문의 이 줄에는 금액이 적혀 있지 않음"


def test_heading_without_amounts_is_not_reported(tmp_path: Path, rule: Rule) -> None:
    cash = ("현금", "3,000", "2,000")
    printed = [("자산", "", ""), ("부채", "", ""), cash]
    found = _verify(tmp_path, rule, printed, [("자산", "-", "-"), cash])
    assert _brief(found) == [("현금", CURRENT, OK), ("현금", PRIOR, OK)]


def test_net_line_and_its_part_with_a_different_name(tmp_path: Path, rule: Rule) -> None:
    printed = [("기타이익", "7,000", "4,000"), CASH]
    report = [("기타이익(손실)", "3,000", "(1,000)"), ("기타수익", "7,000", "4,000"), CASH]
    assert {f.verdict for f in _verify(tmp_path, rule, printed, report)} == {OK}


def test_amount_on_a_differently_named_line(tmp_path: Path, rule: Rule) -> None:
    printed = [("대여금의 감소", "", "5,000"), ("기타채권의 감소", "3,000", "-")]
    report = [("대여금의 감소", "3,000", "5,000")]
    (current, _, unpaired) = _verify(tmp_path, rule, printed, report, code="CF_S")
    assert current.verdict is REVIEW
    assert "기타채권의 감소" in current.reason
    assert unpaired.verdict is UNKNOWN


def test_blank_total_is_not_explained_by_the_other_total(tmp_path: Path, rule: Rule) -> None:
    printed = [("자산총계", "", "5,000"), ("부채와자본총계", "9,000", "5,000")]
    report = [("자산총계", "9,000", "5,000"), ("부채와자본총계", "9,000", "5,000")]
    found = _verify(tmp_path, rule, printed, report)
    assert found[0].verdict is DIFFERENT
    assert "비어 있음" in found[0].reason


def test_net_cash_change_before_and_after_exchange_differences(tmp_path: Path, rule: Rule) -> None:
    exchange = ("현금의 환율변동효과", "3,000", "-")
    printed = [("현금의 순증가", "9,000", "5,000"), exchange]
    report = [("현금의 순증가", "6,000", "5,000"), exchange]
    assert _verify(tmp_path, rule, printed, report, code="CF_S")[0].verdict is REVIEW


def test_names_swapped_between_two_lines(tmp_path: Path, rule: Rule) -> None:
    equity = ("자본", "10,500", "9,400")
    printed = [equity, ("자본조정", "10,000", "9,000"), ("기타포괄손익", "500", "400")]
    report = [equity, ("자본조정", "500", "400"), ("기타포괄손익", "10,000", "9,000")]
    found = _verify(tmp_path, rule, printed, report)[2:]
    assert {f.verdict for f in found} == {Verdict.POSSIBLE}
    assert "감사보고서의 다른 항목(기타포괄손익) 금액과 두 기간 모두 같음" in found[0].reason
    assert "소계" in found[0].reason
    assert found[0].cause is Cause.LABEL


INVESTING: Row = ("투자활동현금흐름", "7,000", "3,000")
RISE, FALL = ("(2,000)", "(1,000)"), ("9,000", "4,000")


def _labels(found: Sequence[Finding]) -> list[str]:
    return [f.total_label for f in found if f.cause is Cause.LABEL]


def test_swapped_name_under_nested_subtotals(tmp_path: Path, rule: Rule) -> None:
    """감사보고서가 유입액과 유출액으로 나누고 유출을 양수로 적어도 투자활동 소계로 확인한다."""
    printed = [INVESTING, ("예금의 증가", *FALL), ("예금의 감소", *RISE)]
    report = [
        INVESTING,
        ("1. 투자활동으로 인한 현금유입액", *FALL),
        ("예금의 감소", *FALL),
        ("2. 투자활동으로 인한 현금유출액", *RISE),
        ("예금의 증가", "2,000", "1,000"),
    ]
    found = _verify(tmp_path, rule, printed, report, code="CF_S")
    assert _labels(found) == ["예금의 증가"] * YEARS


def test_swapped_name_above_the_total(tmp_path: Path, rule: Rule) -> None:
    """자본총계는 항목들의 아래에 온다."""
    total = ("자본총계", "10,500", "9,400")
    printed = [
        ("자본금", "-", "-"),
        ("자본조정", "10,000", "9,000"),
        ("기타포괄손익", "500", "400"),
    ]
    report = [("자본금", "-", "-"), ("자본조정", "500", "400"), ("기타포괄손익", "10,000", "9,000")]
    debt = [("비유동부채", "700", "600"), ("부채총계", "700", "600")]
    # 금액 없는 제목 줄은 감사보고서에서 읽지 않는다.
    mine, theirs = [*debt, ("자본", "", ""), *printed, total], [*debt, *report, total]
    found = _verify(tmp_path, rule, mine, theirs)
    assert set(_labels(found)) == {"자본조정", "기타포괄손익"}


@pytest.mark.parametrize(
    "report",
    [
        # 한 줄이 감사보고서에서는 재무활동에 있다.
        [
            ("투자활동현금흐름", *RISE),
            ("예금의 증가", *RISE),
            ("재무활동현금흐름", *FALL),
            ("예금의 감소", *FALL),
        ],
        # 구역은 같지만 소계가 맞지 않는다.
        [("투자활동현금흐름", "1", "1"), ("예금의 증가", *RISE), ("예금의 감소", *FALL)],
        # 소계가 없다.
        [("예금의 증가", *RISE), ("예금의 감소", *FALL)],
    ],
)
def test_swapped_name_needs_the_same_section_and_its_subtotal(
    tmp_path: Path, rule: Rule, report: list[Row]
) -> None:
    printed = [INVESTING, ("예금의 증가", *FALL), ("예금의 감소", *RISE)]
    assert _labels(_verify(tmp_path, rule, printed, report, code="CF_S")) == []


def test_same_subtotals_in_another_section_are_not_swapped(tmp_path: Path, rule: Rule) -> None:
    """본문의 투자활동과 감사보고서의 재무활동은 소계가 저마다 맞아도 다른 구역이다."""
    printed = [INVESTING, ("예금의 증가", *FALL), ("예금의 감소", *RISE)]
    report = [
        ("재무활동현금흐름", "7,000", "3,000"),
        ("예금의 증가", *RISE),
        ("예금의 감소", *FALL),
    ]
    assert _labels(_verify(tmp_path, rule, printed, report, code="CF_S")) == []


def test_swapped_name_is_never_an_error(tmp_path: Path, rule: Rule) -> None:
    """이름만으로는 다른 항목일 수 있다. 금액과 부호의 차이만 오류로 확정한다."""
    equity = ("자본", "10,500", "9,400")
    printed = [equity, ("자본조정", "10,000", "9,000"), ("기타포괄손익", "500", "400")]
    printed += [("자본금", "8,000", "7,000"), ("이익잉여금", "6,000", "3,000")]
    report = [equity, ("자본조정", "500", "400"), ("기타포괄손익", "10,000", "9,000")]
    report += [("자본금", "8,000", "1,000"), ("이익잉여금", "6,000", "(3,000)")]
    found = _verify(tmp_path, rule, printed, report)[2:]
    assert [f.verdict for f in found[:4]] == [Verdict.POSSIBLE] * 4
    assert [f.verdict for f in found[4:]] == [OK, DIFFERENT, OK, DIFFERENT]


@pytest.mark.parametrize(
    ("printed", "report", "verdicts"),
    [
        # 비용을 양수로 적는지 음수로 적는지는 회사가 정한다.
        (("500,000", "400,000"), ("(500,000)", "(400,000)"), [OK, OK]),
        (("500,000", "-"), ("(500,000)", "-"), [OK]),
        # 한 기간만 부호가 반대면 어느 한쪽이 틀렸다.
        (("500,000", "400,000"), ("500,000", "(400,000)"), [OK, DIFFERENT]),
        (("500,000", "400,000"), ("(500,000)", "400,000"), [DIFFERENT, OK]),
        # 부호 표시가 반대인 줄에서도 다른 기간의 금액 차이를 본다.
        (("500,000", "9,400,000"), ("(500,000)", "(4,900,000)"), [OK, DIFFERENT]),
    ],
)
def test_signs(
    tmp_path: Path, rule: Rule, printed: tuple[str, str], report: tuple[str, str], verdicts: object
) -> None:
    found = _verify(
        tmp_path, rule, [("법인세비용", *printed)], [("법인세비용", *report)], code="CF_S"
    )
    assert [f.verdict for f in found] == verdicts


def test_opposite_sign_in_one_year_is_a_sign_problem(tmp_path: Path, rule: Rule) -> None:
    rows = [("법인세비용", "500,000", "400,000")]
    found = _verify(tmp_path, rule, rows, [("법인세비용", "(500,000)", "400,000")])
    assert [f.cause for f in found] == [Cause.SIGN, None]


def test_difference_equal_to_a_line_of_its_own_in_the_balance_sheet(
    tmp_path: Path, rule: Rule
) -> None:
    """매각예정자산을 유동자산 소계에 넣은 표와 따로 둔 표."""
    printed = [("유동자산", "9,000", "5,000"), ("매각예정자산", "3,000", "-")]
    report = [("유동자산", "6,000", "5,000"), ("매각예정자산", "3,000", "-")]
    found = _verify(tmp_path, rule, printed, report)
    assert found[0].verdict is REVIEW
    assert "매각예정자산" in found[0].reason
    flows = _verify(tmp_path, rule, printed, report, code="CF_S")
    assert flows[0].verdict is DIFFERENT


def test_difference_equal_to_an_unpaired_line(tmp_path: Path, rule: Rule) -> None:
    printed = [("기타", "9,000", "5,000")]
    report = [("기타", "6,000", "5,000"), ("이자수취", "3,000", "-")]
    (current, _) = _verify(tmp_path, rule, printed, report, code="CF_S")
    assert current.verdict is REVIEW


def test_moved_between_two_lines(tmp_path: Path, rule: Rule) -> None:
    printed = [("기타금융부채", "9,000", "5,000"), ("기타부채", "1,600", "1,500")]
    report = [("기타금융부채", "4,000", "5,000"), ("기타부채", "6,600", "1,500")]
    found = _verify(tmp_path, rule, printed, report)
    assert [f.verdict for f in found] == [DIFFERENT, OK, DIFFERENT, OK]
    assert found[0].reason.endswith("기타부채 항목과 분류가 달라진 금액일 수 있음")


def test_small_difference_from_added_rounding(tmp_path: Path, rule: Rule) -> None:
    rows = [(f"항목{i}", f"{i + 1}0,000", "7") for i in range(9)]
    printed = [("매출원가", "50,003", "900,000"), *rows]
    report = [("매출원가", "50,000", "900,000"), *rows]
    found = _verify(tmp_path, rule, printed, report)
    assert found[0].verdict is REVIEW
    assert "반올림" in found[0].reason


def test_rounding_unit_is_allowed(tmp_path: Path, rule: Rule) -> None:
    printed = [("자산총계", "1,499,600", "900,000")]
    found = _verify(tmp_path, rule, printed, [("자산총계", "1,500", "900")], unit_name="천원")
    assert [f.verdict for f in found] == [OK, OK]


@pytest.mark.parametrize(
    ("printed", "report", "verdict", "reason"),
    [
        ("", "9,000", DIFFERENT, "보고서 본문에 금액이 비어 있음"),
        ("9,000", "", REVIEW, "감사보고서에 금액이 비어 있음"),
        ("9,000", "9,0,0", UNKNOWN, "감사보고서의 금액을 읽을 수 없음: 9,0,0"),
        ("9,0,0", "9,000", UNKNOWN, "보고서 본문의 금액을 읽을 수 없음: 9,0,0"),
    ],
)
def test_blank_and_unreadable_cells(
    tmp_path: Path, rule: Rule, printed: str, report: str, verdict: Verdict, reason: str
) -> None:
    found = _verify(tmp_path, rule, [("자산", "5,000", printed)], [("자산", "5,000", report)])
    assert found[1].verdict is verdict
    assert reason in found[1].reason


def test_only_zeros_in_the_other_year_do_not_confirm_the_line(tmp_path: Path, rule: Rule) -> None:
    found = _verify(tmp_path, rule, [("상환", "3,000", "")], [("상환", "9,000", "-")])
    assert [f.verdict for f in found] == [REVIEW]


def test_unaudited_year_is_left_out(tmp_path: Path, rule: Rule) -> None:
    header = ("과 목", "주석", "제 25(당) 기", "제 24(전) 기(감사받지 아니한 재무제표)")
    audit = audited("재무상태표", ("자산", "", "500", "7,000"), header=header)
    group = tagged("BS_S", Tagged("자산", "a", ("500", "9,000")))
    path = build_filing(tmp_path / "f.zip", group, separate=[audit])
    found = verify_audited_amounts(rule, load_statements(path), load_audited(path))
    assert _brief(found) == [("자산", CURRENT, OK)]


def test_blank_line_itemized_below(tmp_path: Path, rule: Rule) -> None:
    """본문이 한 기간만 합계를 비우고 아래 줄로 나누어 적은 경우."""
    printed = [
        ("유형자산의 취득", "(900)", ""),
        ("건물의 취득", "", "(1,200)"),
        ("기계장치의 취득", "", "(300)"),
        ("보증금의 증가", "(50)", "(40)"),
    ]
    report = [("유형자산의 취득", "(900)", "(1,500)"), ("보증금의 증가", "(50)", "(40)")]
    found = _verify(tmp_path, rule, printed, report, code="CF_S")
    assert _brief(found)[1] == ("유형자산의 취득", PRIOR, REVIEW)
    assert "아래 줄로 나누어 적음" in found[1].reason
    printed[2] = ("기계장치의 취득", "", "(310)")
    found = _verify(tmp_path, rule, printed, report, code="CF_S")
    assert _brief(found)[1] == ("유형자산의 취득", PRIOR, DIFFERENT)


PROFIT: Row = ("당기순이익", "9,000", "8,000")
# 큰 제목은 비우고, 소계와 그 아래 세부 줄에 같은 금액을 다시 적는다.
HEADED: list[Row] = [
    PROFIT,
    ("기타포괄손익", "", "-"),
    ("재분류되지 않는 포괄손익:", "(180)", "(100)"),
    ("공정가치평가손익", "-", "-"),
    ("지분법자본변동", "(130)", "(100)"),
    ("재측정요소", "(50)", "-"),
    ("재분류되는 포괄손익:", "(270)", "400"),
    ("해외사업환산손익", "(270)", "400"),
    ("총포괄손익", "8,550", "8,300"),
]


def _headed(
    tmp_path: Path, rule: Rule, amounts: tuple[str, str], report: list[Row]
) -> list[Finding]:
    printed = [PROFIT, ("기타포괄손익", *amounts), ("총포괄손익", "8,550", "8,300")]
    found = _verify(tmp_path, rule, printed, report, code="IS_S")
    return [f for f in found if f.total_label == "기타포괄손익"]


def test_heading_without_amount_is_compared_by_the_sum_below(tmp_path: Path, rule: Rule) -> None:
    current, prior = _headed(tmp_path, rule, ("(450)", "300"), HEADED)
    assert (current.verdict, prior.verdict) == (OK, OK)
    assert "아래 세부 금액을 더하면" in current.reason
    assert current.recalculation
    assert current.recalculation.computed == Decimal(-450)
    assert current.recalculation.difference == Decimal(0)
    # 소계에 이미 들어 있는 줄은 다시 더하지 않는다.
    assert [e.label for e in current.evidence[1:]] == [
        "감사보고서 재분류되지 않는 포괄손익:",
        "감사보고서 재분류되는 포괄손익:",
    ]


@pytest.mark.parametrize("amounts", [("(450)", "200"), ("(550)", "300")])
def test_sum_below_a_heading_must_match_in_both_years(
    tmp_path: Path, rule: Rule, amounts: tuple[str, str]
) -> None:
    current, prior = _headed(tmp_path, rule, amounts, HEADED)
    assert current.verdict is UNKNOWN
    assert "빈칸" in current.reason
    # `-`는 0이라고 적은 것이라 지금처럼 차이로 본다.
    assert prior.verdict is REVIEW


def test_unreadable_amount_below_a_heading(tmp_path: Path, rule: Rule) -> None:
    details = [("지분법자본변동", "(180)", "(100)"), ("재측정요소", "1,2,3", "400")]
    report = [*HEADED[:2], ("평가손익", "-", "-"), *details, HEADED[-1]]
    current, _ = _headed(tmp_path, rule, ("(450)", "300"), report)
    assert current.verdict is UNKNOWN
    assert "읽을 수 없는 금액" in current.reason


def test_empty_lines_below_a_heading_do_not_widen_the_tolerance(tmp_path: Path, rule: Rule) -> None:
    empty: list[Row] = [(f"평가손익{i}", "-", "-") for i in range(5)]
    report = [*HEADED[:2], *empty, *HEADED[2:]]
    current, _ = _headed(tmp_path, rule, ("(455)", "300"), report)
    assert current.verdict is UNKNOWN


def test_line_with_its_own_mismatch_is_not_a_part_of_a_heading(tmp_path: Path, rule: Rule) -> None:
    """세부 줄이 본문의 같은 줄과 다르면, 그 금액으로 위 제목 줄이 맞다고 하지 않는다."""
    other: Row = ("해외사업환산손익", "300", "200")
    printed = [PROFIT, ("기타포괄손익", "700", "300"), ("파생상품평가손익", "900", "100"), other]
    report = [PROFIT, ("기타포괄손익", "", "-"), ("파생상품평가손익", "400", "100"), other]
    found = _verify(tmp_path, rule, printed, report, code="IS_S")
    assert OK not in [f.verdict for f in found if f.total_label == "기타포괄손익"]


TAX: Row = ("법인세효과", "(300)", "(100)")


@pytest.mark.parametrize(
    ("printed_tax", "audited_tax", "verdict"),
    [([], [TAX], REVIEW), ([TAX], [], REVIEW), ([TAX], [TAX], DIFFERENT), ([], [], DIFFERENT)],
)
def test_other_comprehensive_income_before_and_after_tax(
    tmp_path: Path, rule: Rule, printed_tax: list[Row], audited_tax: list[Row], verdict: Verdict
) -> None:
    """한 문서만 법인세효과를 따로 적으면 같은 이름의 줄이 한쪽은 세전, 한쪽은 세후 금액이다."""
    printed: list[Row] = [("매출액", "5,000", "4,000"), ("기타포괄손익", "1,570", "700")]
    report: list[Row] = [*printed, ("금융자산평가손익", "2,420", "290"), *audited_tax]
    printed += [("금융자산평가손익", "2,220", "290"), *printed_tax]
    found = _verify(tmp_path, rule, printed, report, code="IS_S")
    assert _brief(found)[4] == ("금융자산평가손익", CURRENT, verdict)


def test_tax_line_explains_only_other_comprehensive_income(tmp_path: Path, rule: Rule) -> None:
    income: Row = ("기타포괄손익", "1,570", "700")
    printed = [("매출액", "5,000", "4,000"), income, ("기본주당이익", "244", "207")]
    report = [("매출액", "5,000", "4,050"), income, TAX, ("기본주당이익", "244", "211")]
    found = _verify(tmp_path, rule, printed, report, code="IS_S")
    assert [f.verdict for f in found] == [OK, DIFFERENT, OK, OK, OK, DIFFERENT]


def test_profit_of_the_owners_is_not_earnings_per_share(tmp_path: Path, rule: Rule) -> None:
    """붙여 쓴 `지배주주당기순이익`에는 `주당`이 들어 있다."""
    owners = "지배주주당기총포괄이익"
    found = _verify(
        tmp_path, rule, [CASH, (owners, "500", "9,000")], [CASH, (owners, "502", "9,000")]
    )
    assert (found[2].verdict, found[2].cause) == (REVIEW, Cause.COVERAGE)
    income: Row = ("기타포괄손익", "1,570", "700")
    printed = [("매출액", "5,000", "4,000"), income, (owners, "24,400", "2,070")]
    report = [printed[0], income, TAX, (owners, "24,400", "2,110")]
    found = _verify(tmp_path, rule, printed, report, code="IS_S")
    assert [f.verdict for f in found] == [OK, OK, OK, OK, OK, REVIEW]


def test_missing_documents(tmp_path: Path, rule: Rule) -> None:
    group = tagged("BS_S", Tagged("자산", "a", ("500", "9,000")))
    equity = tagged("EF_S", Tagged("기말", "a", ("500", "9,000")), terms=DURATION)
    path = build_filing(tmp_path / "f.zip", group, equity)
    (finding,) = verify_audited_amounts(rule, load_statements(path), load_audited(path))
    assert finding.reason == "첨부된 감사보고서가 없음"
    bad = audited("재무상태표", ("자산", "", "500", "9,000"), unit_name="USD")
    path = build_filing(tmp_path / "g.zip", group, separate=[bad])
    (finding,) = verify_audited_amounts(rule, load_statements(path), load_audited(path))
    assert (
        finding.reason
        == "감사보고서의 재무상태표를 읽지 못함: 재무상태표: 금액 단위를 알 수 없음: USD"
    )
    path = build_filing(tmp_path / "h.zip", separate=[bad])
    (finding,) = verify_audited_amounts(rule, load_statements(path), load_audited(path))
    assert finding.reason == "XBRL 항목 이름이 붙은 재무제표를 찾지 못함"
    (finding,) = verify_audited_amounts(rule, None, None)
    assert finding.reason == "공시 원본이 없어 비교하지 않음"


def test_rows_without_item_names_are_compared_by_label(tmp_path: Path, rule: Rule) -> None:
    """2023 사업연도 본문은 칸에 XBRL 항목 이름이 없는 경우가 많다."""
    group = tagged("BS_S", Tagged("자산", "", ("500", "9,000")))
    path = build_filing(
        tmp_path / "f.zip", group, separate=[audited("재무상태표", ("자산", "", "500", "7,000"))]
    )
    found = verify_audited_amounts(rule, load_statements(path), load_audited(path))
    assert _brief(found) == [("자산", CURRENT, OK), ("자산", PRIOR, DIFFERENT)]


def test_statement_without_amounts_is_reported(tmp_path: Path, rule: Rule) -> None:
    group = tagged("BS_S", Tagged("자산", "", ("", "")))
    path = build_filing(
        tmp_path / "f.zip", group, separate=[audited("재무상태표", ("자산", "", "500", "7,000"))]
    )
    (finding,) = verify_audited_amounts(rule, load_statements(path), load_audited(path))
    assert finding.verdict is UNKNOWN
    assert finding.reason == "본문의 표에서 금액이 적힌 줄을 찾지 못함"


def test_unreadable_statement_is_reported(tmp_path: Path, rule: Rule) -> None:
    unmarked = tagged("BS", Tagged("자산", "", ("500", "9,000")))
    # 자본변동표는 감사보고서와 비교하지 않으므로 남기지 않는다.
    equity = tagged("EF", Tagged("기말", "a", ("500", "9,000")), terms=DURATION)
    path = build_filing(tmp_path / "f.zip", unmarked, equity)
    found = verify_audited_amounts(rule, load_statements(path), load_audited(path))
    assert {f.scope for f in found} == set(Scope)
    assert {f.verdict for f in found} == {UNKNOWN}
    assert {f.reason for f in found} == {"재무상태표를 읽지 못함: 표에 연결·별도 표시가 없음"}


def test_statement_missing_from_a_readable_report(tmp_path: Path, rule: Rule) -> None:
    group = tagged("BS_S", Tagged("자산", "a", ("500", "9,000")))
    other = audited("현금흐름표", ("자산", "", "500", "9,000"))
    path = build_filing(tmp_path / "f.zip", group, separate=[other])
    (finding,) = verify_audited_amounts(rule, load_statements(path), load_audited(path))
    assert finding.reason == "감사보고서의 재무상태표를 읽지 못함: 표를 찾지 못함"


def test_outside_the_rule_period_and_scope(tmp_path: Path, rule: Rule) -> None:
    late = rule.model_copy(update={"valid_to": rule.valid_from})
    (finding,) = _verify(tmp_path, late, [("자산", "500", "400")], [("자산", "500", "400")])
    assert finding.reason == "규칙의 유효기간 밖"
    narrow = rule.model_copy(
        update={"applies_to": rule.applies_to.model_copy(update={"scopes": ()})}
    )
    assert _verify(tmp_path, narrow, [("자산", "500", "400")], [("자산", "500", "400")]) == ()


def test_lines_joined_in_the_audit_report_are_named(tmp_path: Path, rule: Rule) -> None:
    printed = [("사채", "40,000", "30,000"), ("사채할인발행차금", "-1,000", "-900")]
    found = _verify(tmp_path, rule, printed, [("사채", "39,000", "29,100")])
    assert _brief(found) == [
        ("사채", CURRENT, REVIEW),
        ("사채", PRIOR, REVIEW),
        ("사채할인발행차금", "None", UNKNOWN),
    ]
    notes = {f.coverage.note for f in found if f.coverage}
    assert notes == {"본문의 사채 + 사채할인발행차금 = 감사보고서의 사채. 두 기간 모두 맞음"}
    # 기간마다 그 기간의 금액과 원문 위치를 적는다.
    current = [("사채", 40000), ("사채할인발행차금", -1000), ("사채", 39000)]
    prior = [("사채", 30000), ("사채할인발행차금", -900), ("사채", 29100)]
    lines = [f.coverage.evidence for f in found if f.coverage]
    assert [[(e.label, int(e.value)) for e in some] for some in lines] == [current, prior, current]
    assert [e.location.file for e in lines[0]] == [
        "20260318000001.xml",
        "20260318000001.xml",
        "20260318000001_00760.xml",
    ]


def test_joined_outflows_written_with_the_other_sign(tmp_path: Path, rule: Rule) -> None:
    report = [("단기차입금의 상환", "6,000", "5,000"), ("유동성장기부채의 상환", "4,000", "4,000")]
    printed = [("차입금의 상환", "-10,000", "-9,000")]
    (found,) = _verify(tmp_path, rule, printed, report, code="CF_S")
    assert found.verdict is UNKNOWN
    assert found.coverage is not None
    assert found.coverage.note.endswith("두 기간 모두 맞음(부호는 반대로 적음)")


def test_several_groups_are_not_narrowed_to_one(tmp_path: Path, rule: Rule) -> None:
    amounts = [("6,000", "5,000"), ("4,000", "4,000"), ("7,000", "7,000"), ("3,000", "2,000")]
    report = [(name, *pair) for name, pair in zip("가나다라", amounts, strict=True)]
    (found,) = _verify(tmp_path, rule, [("기타채권", "10,000", "9,000")], report)
    assert found.coverage == Coverage("두 기간 모두 맞는 줄 묶음이 2개라 어느 것인지 정하지 못함")


def test_settled_difference_has_no_coverage(tmp_path: Path, rule: Rule) -> None:
    """오류로 판정한 차이를 범위 차이라고 설명하지 않는다."""
    printed = [("매출채권", "10,000", "9,000"), ("기타채권", "2,000", "3,000")]
    report = [("매출채권", "10,000", "7,000"), ("기타채권", "2,000", "5,000")]
    found = _verify(tmp_path, rule, printed, report)
    assert [f.verdict for f in found] == [OK, DIFFERENT, OK, DIFFERENT]
    assert not any(f.coverage for f in found)


@pytest.mark.parametrize("amounts", [("０", "9,000"), ("0", "0")])
def test_lines_without_usable_amounts_are_not_joined(
    tmp_path: Path, rule: Rule, amounts: tuple[str, str]
) -> None:
    found = _verify(tmp_path, rule, [("기타채권", *amounts), CASH], [("미수금", "1,000", "900")])
    assert not any(f.coverage for f in found)


def _linked(
    tmp_path: Path, rule: Rule, printed: Row, report: Row
) -> tuple[tuple[Finding, ...], tuple[int, ...]]:
    """이름이 다른 두 줄을 모델이 이었을 때의 결과와, 코드가 잇지 못한 줄의 번호."""
    row = Tagged(printed[0], "dart_1", printed[1:])
    cash = Tagged(CASH[0], "dart_0", CASH[1:])
    audit = audited("재무상태표", *((r[0], "", *r[1:]) for r in (CASH, report)))
    path = build_filing(tmp_path / "f.zip", tagged("BS_S", cash, row), separate=[audit])
    (table,) = compared_tables(rule, load_statements(path), load_audited(path))
    assert isinstance(table, Table)
    return verify_linked(table, 1, table.audited[1]), unlinked_rows(table)


@pytest.mark.parametrize(
    ("report", "expected"),
    [
        (("상품", "7,000", "6,100"), [OK, Verdict.POSSIBLE]),
        (("상품", "7,100", "6,100"), [REVIEW, REVIEW]),
        (("상품", "(7,000)", "6,100"), [OK, Verdict.POSSIBLE]),
    ],
)
def test_a_row_the_model_linked_is_never_an_error(
    tmp_path: Path, rule: Rule, report: Row, expected: list[Verdict]
) -> None:
    findings, unlinked = _linked(tmp_path, rule, ("재고자산", "7,000", "6,000"), report)
    assert unlinked == (1,)
    assert [f.verdict for f in findings] == expected
    assert all("모델이 이은 항목(감사보고서 상품)" in f.reason for f in findings)


def test_a_linked_row_without_a_shared_period_is_unverifiable(tmp_path: Path, rule: Rule) -> None:
    group = tagged("BS_S", Tagged("재고자산", "dart_1", ["-", "7,000"]))
    audit = audited(
        "재무상태표",
        ("상품", "", "-"),
        ("현금", "", "5,000"),
        header=("과 목", "주석", "제 25(당) 기"),
    )
    path = build_filing(tmp_path / "f.zip", group, separate=[audit])
    (table,) = compared_tables(rule, load_statements(path), load_audited(path))
    assert isinstance(table, Table)
    (found,) = verify_linked(table, 0, table.audited[0])
    assert (found.verdict, found.period) == (UNKNOWN, None)
