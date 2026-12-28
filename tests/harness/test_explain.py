import json
from pathlib import Path
from typing import Any

import pytest

from tests.xbrl_builder import FactSpec, RelationSpec, ReportSpec, build
from worker.harness.explain import State, explain
from worker.harness.model import ModelError, Reply
from worker.harness.prompt import messages
from worker.parsing.xbrl import load_report
from worker.verifier.calculation import verify_calculations
from worker.verifier.error_cause import ErrorCause
from worker.verifier.finding import Cause, Finding, Verdict
from worker.verifier.table import SumTables, calculation_rule
from worker.verifier.two_errors import STALE_TOTAL

TOTAL, CASH, STOCK, ALLOWANCE = (f"ifrs-full_{n}" for n in ("Total", "Cash", "Stock", "Allowance"))
WEIGHTS = {CASH: "1", STOCK: "1", ALLOWANCE: "-1"}
RIGHT: dict[str, Any] = {
    "has_error": True,
    "row": "R03",
    "cause": "전기 수치 복사",
    "recalculated": "1,166,000,000",
    "evidence": ["R01", "R03"],
    "explanation": "당기 값이 전기 값과 같다.",
}


class Script:
    """미리 적은 답을 차례로 준다."""

    def __init__(self, *answers: str | Reply | Exception) -> None:
        self.answers = list(answers)
        self.asked: list[list[dict[str, str]]] = []

    def ask(self, asked: list[dict[str, str]]) -> Reply:
        self.asked.append(list(asked))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, Reply) else reply(answer)


def reply(content: str, *, finished: bool = True) -> Reply:
    return Reply(content, finished, "base-v1", {"completion_tokens": 7}, 0.5)


def text(**changes: object) -> str:
    return json.dumps(RIGHT | changes, ensure_ascii=False)


def filing(
    tmp_path: Path,
    *shown: int | None,
    prior: tuple[int, ...] = (1101, 791, 377, 67),
    decimals: str = "-6",
) -> tuple[SumTables, Finding]:
    facts = [
        FactSpec(concept, f"{value}000000", period=period, decimals=decimals)
        for period, values in (("2024-12-31", prior), ("2025-12-31", shown))
        for concept, value in zip((TOTAL, *WEIGHTS), values, strict=True)
        if value is not None
    ]
    report = load_report(
        build(tmp_path / "r.zip", ReportSpec(facts, [RelationSpec(TOTAL, WEIGHTS)]))
    )
    return SumTables(report), verify_calculations(report, calculation_rule())[-1]


def copied(tmp_path: Path) -> tuple[SumTables, Finding]:
    """재고(R03)에 전기 값을 적은 공시."""
    tables, finding = filing(tmp_path, 1204, 862, 377, 73)
    assert (finding.verdict, finding.cause) == (Verdict.ERROR, Cause.AMOUNT)
    return tables, finding


def test_an_answer_that_passes_the_checks(tmp_path: Path) -> None:
    tables, finding = copied(tmp_path)
    model = Script(text())
    result = explain(finding, tables, model)
    assert result is not None
    assert (result.state, result.cause, result.row) == (State.POSSIBLE, ErrorCause.PRIOR, "R03")
    assert result.label == STOCK
    assert result.text == "당기 값이 전기 값과 같다."
    assert [a.problems for a in result.attempts] == [()]
    table = tables.of(finding)
    assert table is not None
    # 학습할 때와 같은 질문이어야 한다.
    assert model.asked == [messages(table)]


@pytest.mark.parametrize(
    ("wrong", "problem"),
    [
        ("오류가 있습니다.", "JSON"),
        (text(evidence=["R01", "R09"]), "R09"),
        (text(recalculated="1,204,000,000"), "다시 계산한 합계"),
        (
            text(has_error=False, row=None, cause="오류 없음", evidence=[]),
            "허용 오차를 넘어",
        ),
        (text(row="R02"), "R02"),
        (text(cause="부호 오류"), "부호 오류"),
    ],
)
def test_a_wrong_answer_is_sent_back_with_the_reason(
    tmp_path: Path, wrong: str, problem: str
) -> None:
    tables, finding = copied(tmp_path)
    model = Script(wrong, text())
    result = explain(finding, tables, model)
    assert result is not None
    assert result.state is State.POSSIBLE
    first, second = result.attempts
    assert any(problem in found for found in first.problems)
    assert second.problems == ()
    *before, answer, feedback = model.asked[1]
    assert before == model.asked[0]
    assert answer == {"role": "assistant", "content": wrong}
    assert feedback["role"] == "user"
    assert problem in feedback["content"]


def test_the_feedback_does_not_give_the_answer_away(tmp_path: Path) -> None:
    tables, finding = copied(tmp_path)
    model = Script(text(row="R02", evidence=["R02"]), text())
    explain(finding, tables, model)
    feedback = model.asked[1][-1]["content"]
    assert "R03" not in feedback


def test_it_stops_after_two_corrections(tmp_path: Path) -> None:
    tables, finding = copied(tmp_path)
    model = Script(*[text(row="R02")] * 4)
    result = explain(finding, tables, model)
    assert result is not None
    assert len(result.attempts) == 3
    assert result.state is State.UNCONFIRMED
    assert (result.cause, result.row, result.text) == (None, None, "")


def test_a_cut_answer_is_asked_again_from_the_start(tmp_path: Path) -> None:
    tables, finding = copied(tmp_path)
    model = Script(reply("", finished=False), text())
    result = explain(finding, tables, model)
    assert result is not None
    assert result.state is State.POSSIBLE
    assert model.asked[1] == model.asked[0]


def test_a_failed_call_is_not_a_wrong_answer(tmp_path: Path) -> None:
    tables, finding = copied(tmp_path)
    result = explain(finding, tables, Script(text(row="R02"), ModelError("HTTP 500")))
    assert result is not None
    assert result.state is State.FAILED
    assert result.reason == "HTTP 500"
    assert len(result.attempts) == 1


def test_a_sign_the_code_already_explained_is_not_asked(tmp_path: Path) -> None:
    tables, finding = filing(tmp_path, 1204, -862, 415, 73)
    assert finding.cause is Cause.SIGN
    assert explain(finding, tables, Script()) is None


def test_a_consistent_total_is_not_asked(tmp_path: Path) -> None:
    tables, finding = filing(tmp_path, 1204, 862, 415, 73)
    assert finding.verdict is Verdict.CONSISTENT
    assert explain(finding, tables, Script()) is None


def test_a_total_wrong_in_every_year_is_not_asked(tmp_path: Path) -> None:
    """잘못 선언한 계산식에 별도와 같은 금액이 있으면 모델이 연결·별도 혼용으로 잘못 답한다."""
    tables, finding = filing(tmp_path, 1204, 862, 377, 73, prior=(1300, 791, 377, 67))
    assert finding.cause is Cause.RELATION
    assert explain(finding, tables, Script()) is None


def test_missing_items_are_left_to_a_person(tmp_path: Path) -> None:
    """빠진 항목이 원인일 수 있는데 표와 질문에는 그 사실이 나오지 않는다."""
    tables, finding = filing(tmp_path, 1204, 862, None, 73)
    assert finding.missing
    result = explain(finding, tables, Script())
    assert result is not None
    assert result.state is State.UNCONFIRMED
    assert "없는" in result.reason


def test_nothing_is_asked_when_no_cause_fits(tmp_path: Path) -> None:
    """목록의 어떤 원인도 맞지 않으면 모델은 틀린 원인을 고를 수밖에 없다."""
    tables, finding = filing(tmp_path, 1204, 862, 390, 73)
    result = explain(finding, tables, Script())
    assert result is not None
    assert (result.state, result.attempts) == (State.UNCONFIRMED, ())


def test_unlisted_is_kept_as_unconfirmed_without_asking_again(tmp_path: Path) -> None:
    tables, finding = copied(tmp_path)
    unlisted = text(row=None, cause="목록에 없음", evidence=["R01"])
    model = Script(unlisted)
    result = explain(finding, tables, model)
    assert result is not None
    expected = (State.UNCONFIRMED, ErrorCause.UNLISTED, None)
    assert (result.state, result.cause, result.row) == expected
    assert "목록" in result.reason
    assert [a.problems for a in result.attempts] == [()]


def test_unlisted_must_not_point_at_a_row(tmp_path: Path) -> None:
    tables, finding = copied(tmp_path)
    model = Script(text(cause="목록에 없음"), text())
    result = explain(finding, tables, model)
    assert result is not None
    assert "JSON" in result.attempts[0].problems[0]


def test_the_prompt_lists_every_cause(tmp_path: Path) -> None:
    tables, finding = copied(tmp_path)
    table = tables.of(finding)
    assert table is not None
    asked = messages(table)[-1]["content"]
    assert all(f"- {cause}:" in asked for cause in ErrorCause)


def test_several_candidates_are_kept_as_unconfirmed(tmp_path: Path) -> None:
    # 현금과 재고가 모두 전기와 같아 어느 행이 틀렸는지 표만으로 가릴 수 없다.
    tables, finding = filing(tmp_path, 1204, 791, 377, 73)
    model = Script(text(row=None, cause="후보 여럿", recalculated="1,095,000,000"))
    result = explain(finding, tables, model)
    assert result is not None
    assert (result.state, result.cause, result.row) == (
        State.UNCONFIRMED,
        ErrorCause.AMBIGUOUS,
        None,
    )
    assert "후보" in result.reason


def test_several_candidates_must_be_true_of_the_table(tmp_path: Path) -> None:
    tables, finding = copied(tmp_path)
    model = Script(text(row=None, cause="후보 여럿"), text())
    result = explain(finding, tables, model)
    assert result is not None
    assert result.attempts[0].problems == ("표의 값으로 성립하는 설명이 여럿이 아니다.",)
    assert result.state is State.POSSIBLE


def test_an_equal_amount_does_not_rule_out_a_stale_total(tmp_path: Path) -> None:
    """전기와 같은 금액은 우연일 수 있고 옳은 금액을 모르므로 원인 하나로 단정하지 않는다."""
    tables, finding = copied(tmp_path)
    result = explain(finding, tables, Script(text()))
    assert result is not None
    assert result.note == f"다른 가능성: {STALE_TOTAL}"


def test_a_correction_that_balances_the_total_rules_out_a_stale_one(tmp_path: Path) -> None:
    tables, finding = filing(tmp_path, 1204, 862_000, 415, 73, decimals="-3")
    answer = text(row="R02", cause="단위 착오", recalculated="862,342,000,000")
    result = explain(finding, tables, Script(answer))
    assert result is not None
    assert (result.state, result.note) == (State.POSSIBLE, "")


def test_a_stale_total_is_named_when_no_cause_fits(tmp_path: Path) -> None:
    tables, finding = filing(tmp_path, 1204, 862, 390, 73)
    result = explain(finding, tables, Script())
    assert result is not None
    assert STALE_TOTAL in result.note


def test_one_of_two_errors_passes_when_both_corrections_balance(tmp_path: Path) -> None:
    # 현금은 천 배로, 재고는 두 자리를 바꿔 적었다. 하나만 고쳐서는 합계가 맞지 않는다.
    tables, finding = filing(tmp_path, 1204, 862_000, 145, 73, decimals="-3")
    answer = text(row="R02", cause="단위 착오", recalculated="862,072,000,000")
    result = explain(finding, tables, Script(answer))
    assert result is not None
    assert (result.state, result.cause, result.row) == (State.POSSIBLE, ErrorCause.UNIT, "R02")
    assert result.note == f"함께 고쳐야 합계가 맞음: 자릿수 전치, {STOCK}"


def test_several_second_errors_are_not_narrowed_to_one(tmp_path: Path) -> None:
    # 재고 451을 415로 고치거나 합계 1204를 1240으로 고치면 맞는다.
    tables, finding = filing(tmp_path, 1204, 862_000, 451, 73, decimals="-3")
    answer = text(row="R02", cause="단위 착오", recalculated="862,378,000,000")
    result = explain(finding, tables, Script(answer))
    assert result is not None
    assert result.note == "다른 오류 하나를 함께 고쳐야 합계가 맞음(후보 2개)"
