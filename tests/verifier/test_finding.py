from decimal import Decimal

import pytest

from worker.parsing.model import Scope
from worker.verifier.finding import Cause, Finding, Group, Recalculation, Verdict


def _finding(verdict: Verdict, cause: Cause | None) -> Finding:
    amounts = Recalculation(Decimal(2), Decimal(1), Decimal(1), Decimal(0), "1")
    return Finding(
        "r", 1, verdict, "표", Scope.SEPARATE, None, "c", "항목", "이유", amounts, cause=cause
    )


@pytest.mark.parametrize("verdict", [Verdict.ERROR, Verdict.POSSIBLE, Verdict.REVIEW])
def test_a_mismatch_needs_a_cause(verdict: Verdict) -> None:
    with pytest.raises(ValueError, match="원인"):
        _finding(verdict, None)


@pytest.mark.parametrize("verdict", [Verdict.CONSISTENT, Verdict.NOT_VERIFIABLE])
def test_only_a_mismatch_has_a_cause(verdict: Verdict) -> None:
    assert _finding(verdict, None).group is None
    with pytest.raises(ValueError, match="원인"):
        _finding(verdict, Cause.AMOUNT)


@pytest.mark.parametrize(
    ("cause", "verdict", "group"),
    [
        (Cause.AMOUNT, Verdict.ERROR, Group.AMOUNT),
        (Cause.AMOUNT, Verdict.POSSIBLE, Group.AMOUNT),
        # D등급은 두 금액이 같아야 한다는 근거가 없어 금액이 틀렸다고 의심하지 않는다.
        (Cause.AMOUNT, Verdict.REVIEW, Group.CHECK),
        (Cause.UNIT, Verdict.POSSIBLE, Group.AMOUNT),
        (Cause.SCOPE, Verdict.POSSIBLE, Group.AMOUNT),
        (Cause.COVERAGE, Verdict.POSSIBLE, Group.CHECK),
        (Cause.SIGN, Verdict.POSSIBLE, Group.XBRL),
        (Cause.RELATION, Verdict.POSSIBLE, Group.XBRL),
        (Cause.LABEL, Verdict.POSSIBLE, Group.XBRL),
        (Cause.XBRL_VALUE, Verdict.REVIEW, Group.XBRL),
    ],
)
def test_group_shown_to_the_reader(cause: Cause, verdict: Verdict, group: Group) -> None:
    assert _finding(verdict, cause).group is group
