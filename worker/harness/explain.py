"""합계 불일치의 원인을 모델에 묻고, 답을 코드로 확인해 틀리면 되돌려 고치게 한다.

판정은 규칙 엔진이 낸 그대로 둔다. 모델이 끝내 맞히지 못하면 원인만 "확인 못 함"으로 남긴다.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Protocol

from worker.harness.model import ModelError, Reply
from worker.harness.prompt import Answer, messages, parse
from worker.verifier.error_cause import (
    UNPLACED,
    ErrorCause,
    candidates,
    explanations,
    is_possible,
)
from worker.verifier.finding import Cause, Coverage, Finding
from worker.verifier.table import RULE_ID, SumTable, SumTables
from worker.verifier.two_errors import (
    STALE_TOTAL,
    has_partners,
    is_supported,
    partners,
    rules_out_a_stale_total,
)

MAX_CORRECTIONS = 2


class State(StrEnum):
    # 표의 값과 모순되지 않는다는 뜻이다. 확정이 아니다.
    POSSIBLE = "가능한 원인"
    UNCONFIRMED = "확인 못 함"
    FAILED = "모델 응답 없음"


@dataclass(frozen=True, slots=True)
class Attempt:
    asked: tuple[Mapping[str, str], ...]
    reply: Reply
    # 코드가 찾은 틀린 점. 비어 있으면 통과.
    problems: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Explanation:
    state: State
    # 원인을 적지 못한 까닭. 공시의 내용은 담지 않는다.
    reason: str = ""
    cause: ErrorCause | None = None
    row: str | None = None
    label: str = ""
    # 이 원인만으로 단정하면 안 되는 까닭. 코드가 적는다.
    note: str = ""
    # 모델이 고르고 코드가 합을 확인한 줄 묶음.
    coverage: Coverage | None = None
    # 모델이 쓴 문장. 문장 속 숫자는 확인하지 않는다.
    text: str = ""
    attempts: tuple[Attempt, ...] = ()


class Model(Protocol):
    def ask(self, messages: list[dict[str, str]], /) -> Reply: ...


_UNPLACED_REASONS = {
    ErrorCause.UNLISTED: "모델이 목록의 원인으로 설명하지 못함",
    ErrorCause.AMBIGUOUS: "표만으로는 원인 후보가 여럿이라 하나로 정하지 못함",
}


def explain(finding: Finding, tables: SumTables, model: Model) -> Explanation | None:
    """모델에 물을 지적이 아니면 None. 학습한 합계 표만 묻는다."""
    # 부호가 반대이거나 모든 기간에서 틀린 계산식은 규칙 엔진이 이미 찾아 이유에 적었다.
    if finding.rule_id != RULE_ID or finding.cause is not Cause.AMOUNT:
        return None
    if finding.missing:
        return Explanation(State.UNCONFIRMED, "없는 세부 항목이 원인일 수 있음")
    table = tables.of(finding)
    if table is None:
        return Explanation(State.UNCONFIRMED, "표의 값만으로 규칙 엔진의 계산을 다시 할 수 없음")
    if explanations(table) or has_partners(table):
        result = _ask(table, model)
    else:
        result = Explanation(State.UNCONFIRMED, "표의 값으로 설명되는 원인이 없음")
    return replace(result, note=_note(table, result))


def _note(table: SumTable, result: Explanation) -> str:
    if result.state is State.FAILED:
        return ""
    if result.cause is None or result.row is None:
        return f"다른 가능성: {STALE_TOTAL}"
    if not is_possible(table, result.cause, result.row):
        others = partners(table, result.cause, result.row)
        if len(others) > 1:
            return f"다른 오류 하나를 함께 고쳐야 합계가 맞음(후보 {len(others)}개)"
        names = " / ".join(table.lines[index].label for index in sorted(others[0].rows))
        return f"함께 고쳐야 합계가 맞음: {others[0].cause}, {names}"
    if rules_out_a_stale_total(table, result.cause):
        return ""
    return f"다른 가능성: {STALE_TOTAL}"


def _ask(table: SumTable, model: Model) -> Explanation:
    def check(content: str) -> tuple[Answer | None, tuple[str, ...]]:
        answer = parse(content)
        return answer, _problems(table, answer)

    answer, attempts, failure = converse(messages(table), model, check)
    if answer is None:
        return failed(attempts, failure)
    if answer.row is None:
        # 코드가 확인할 행이 없어 가능한 원인으로 두지 않는다.
        return Explanation(
            State.UNCONFIRMED,
            _UNPLACED_REASONS[answer.cause],
            cause=answer.cause,
            text=answer.explanation,
            attempts=attempts,
        )
    return Explanation(
        State.POSSIBLE,
        cause=answer.cause,
        row=answer.row,
        label=table.lines[table.row_ids.index(answer.row)].label,
        text=answer.explanation,
        attempts=attempts,
    )


def converse[A](
    asked: list[dict[str, str]],
    model: Model,
    check: Callable[[str], tuple[A | None, tuple[str, ...]]],
    corrections: int = MAX_CORRECTIONS,
) -> tuple[A | None, tuple[Attempt, ...], str]:
    """코드의 확인을 통과할 때까지 되돌려 묻는다. 통과한 답, 주고받은 것, 모델 오류를 돌려준다."""
    attempts: list[Attempt] = []
    for _ in range(1 + corrections):
        try:
            reply = model.ask(asked)
        except ModelError as error:
            return None, tuple(attempts), str(error)
        answer, problems = check(reply.content)
        attempts.append(Attempt(tuple(asked), reply, problems))
        if answer is not None and not problems:
            return answer, tuple(attempts), ""
        # 끝맺지 못한 답에는 고칠 내용이 없어 처음부터 다시 묻는다.
        if reply.finished and reply.content:
            asked = [
                *asked,
                {"role": "assistant", "content": reply.content},
                {"role": "user", "content": _feedback(problems)},
            ]
    return None, tuple(attempts), ""


def failed(attempts: tuple[Attempt, ...], failure: str) -> Explanation:
    if failure:
        return Explanation(State.FAILED, failure, attempts=attempts)
    reason = f"모델의 답이 {len(attempts)}번 모두 확인을 통과하지 못함"
    return Explanation(State.UNCONFIRMED, reason, attempts=attempts)


def _problems(table: SumTable, answer: Answer | None) -> tuple[str, ...]:
    if answer is None:
        return ("요구한 형식의 JSON 객체가 아니거나 항목끼리 서로 맞지 않는다.",)
    problems = []
    cited = dict.fromkeys((*answer.evidence, *((answer.row,) if answer.row else ())))
    if invented := [row for row in cited if row not in table.row_ids]:
        problems.append(f"표에 없는 행을 적었다: {', '.join(invented)}")
    if not table.is_computed(answer.recalculated):
        problems.append("recalculated가 표 아래에 적힌 다시 계산한 합계와 다르다.")
    if answer.row is None and answer.cause not in UNPLACED:
        problems.append("오류가 없다고 했지만 차이가 허용 오차를 넘어 맞지 않는다.")
    elif answer.cause is ErrorCause.AMBIGUOUS and len(candidates(table)) < 2:
        problems.append("표의 값으로 성립하는 설명이 여럿이 아니다.")
    elif answer.row in table.row_ids and not is_supported(table, answer.cause, answer.row):
        problems.append(f"{answer.row}에 적은 원인({answer.cause})이 표의 값과 맞지 않는다.")
    return tuple(problems)


def _feedback(problems: Sequence[str]) -> str:
    listed = "\n".join(f"- {problem}" for problem in problems)
    return (
        f"코드로 확인했더니 답에 틀린 점이 있다.\n{listed}\n"
        "질문을 다시 보고 같은 출력 형식의 JSON 객체 하나만 출력한다."
    )
