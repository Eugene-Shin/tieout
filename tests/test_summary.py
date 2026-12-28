from dataclasses import replace
from datetime import date
from decimal import Decimal

from worker.parsing.model import Period, Scope, SourceLocation
from worker.summary import issues, unverified
from worker.verifier.finding import Cause, Evidence, Finding, Recalculation, Verdict


def _finding(
    year: int,
    cause: Cause = Cause.SIGN,
    verdict: Verdict = Verdict.POSSIBLE,
    rule: str = "xbrl-calculation-linkbase",
    amounts: tuple[int, int] = (2, 1),
    lines: tuple[int, int] = (1, 2),
    concept: str = "c",
) -> Finding:
    reported, computed = map(Decimal, amounts)
    return Finding(
        rule_id=rule,
        rule_version=1,
        verdict=verdict,
        statement="표",
        scope=Scope.SEPARATE,
        period=Period(date(year, 12, 31)),
        total_concept=concept,
        total_label=concept,
        reason="이유",
        cause=cause,
        recalculation=Recalculation(reported, computed, reported - computed, Decimal(0), "식"),
        evidence=tuple(
            Evidence(concept, concept, Decimal(1), value, SourceLocation("r.xbrl", line, "c"))
            for value, line in zip((reported, computed), lines, strict=True)
        ),
    )


def test_periods_with_the_same_cause_become_one_issue() -> None:
    found = [_finding(2023), _finding(2024), _finding(2025, Cause.RELATION)]
    assert issues(found) == ((found[0], found[1]), (found[2],))


def test_different_items_rules_and_verdicts_stay_apart() -> None:
    base = _finding(2024)
    others = [
        _finding(2024, concept="d"),
        _finding(2024, rule="note-amount", amounts=(2, 3)),
        _finding(2024, verdict=Verdict.REVIEW),
        replace(base, scope=Scope.CONSOLIDATED),
        replace(base, statement="다른 표"),
    ]
    assert len(issues([base, *others])) == 6


def test_rows_without_an_item_name_are_told_apart_by_place() -> None:
    same_row = [_finding(year, concept="") for year in (2024, 2025)]
    other_row = _finding(2025, concept="", lines=(3, 4))
    assert [len(issue) for issue in issues([*same_row, other_row])] == [2, 1]


def test_errors_come_first_then_by_group() -> None:
    check = _finding(2025, Cause.COVERAGE, concept="a")
    xbrl = _finding(2025, Cause.SIGN, concept="b")
    doubt = _finding(2025, Cause.AMOUNT, concept="c")
    error = _finding(2025, Cause.AMOUNT, Verdict.ERROR, concept="d")
    assert issues([check, xbrl, doubt, error]) == ((error,), (doubt,), (xbrl,), (check,))


def test_the_same_difference_seen_from_the_next_year_is_one_issue() -> None:
    """기말현금이 재무상태표와 다르면 다음 해 기초현금도 같은 두 금액으로 어긋난다."""
    closing = _finding(
        2024, Cause.COVERAGE, rule="closing-cash-balance", amounts=(5, 7), lines=(10, 20)
    )
    opening = _finding(
        2025,
        Cause.AMOUNT,
        Verdict.REVIEW,
        rule="opening-cash-balance",
        amounts=(7, 5),
        lines=(30, 10),
    )
    assert issues([closing, opening]) == ((closing, opening),)
    assert issues([opening, closing]) == ((closing, opening),)
    # 금액만 우연히 같고 가리키는 값이 다르면 묶지 않는다.
    other = _finding(2025, Cause.AMOUNT, Verdict.REVIEW, rule="x", amounts=(7, 5), lines=(30, 40))
    assert len(issues([closing, other])) == 2


def test_consistent_and_unverified_findings_are_not_issues() -> None:
    bad = _finding(2025)
    consistent = replace(bad, verdict=Verdict.CONSISTENT, cause=None)
    missing = replace(bad, verdict=Verdict.NOT_VERIFIABLE, cause=None)
    assert issues([consistent, missing]) == ()
    assert unverified([consistent, missing, missing, bad]) == {bad.rule_id: {"이유": 2}}
