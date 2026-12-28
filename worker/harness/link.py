"""코드가 감사보고서에서 짝을 찾지 못한 줄을 모델에 묻고, 이은 두 줄의 금액을 코드로 비교한다.

모델은 후보의 번호만 고른다. 규칙 엔진의 판정은 그대로 두고 결과를 따로 남긴다. 모델이 이은 것은
틀릴 수 있어 금액이 달라도 "오류"로 판정하지 않는다.
"""

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, replace
from enum import StrEnum

from worker.harness.explain import MAX_CORRECTIONS, Attempt, Model
from worker.harness.mapping import Question, audited_titles, messages, parse, places
from worker.harness.model import ModelError
from worker.parsing.audited import AuditedStatements
from worker.parsing.body import Statement
from worker.parsing.model import Scope
from worker.parsing.statements import FilingStatements
from worker.verifier.audited_amount import unlinked_rows, verify_linked
from worker.verifier.audited_table import Table, compared_tables
from worker.verifier.finding import Finding
from worker.verifier.rule import Rule

_FEEDBACK = (
    "코드로 확인했더니 답에 틀린 점이 있다.\n- {problem}\n"
    "후보를 다시 보고 같은 출력 형식의 JSON 객체 하나만 출력한다."
)


class LinkState(StrEnum):
    LINKED = "이음"
    NONE = "해당 없음"
    UNCONFIRMED = "확인 못 함"
    FAILED = "모델 응답 없음"


@dataclass(frozen=True, slots=True)
class Link:
    """짝을 찾지 못한 본문 줄 하나를 모델에 물은 결과."""

    statement: Statement
    scope: Scope
    label: str
    line: int
    state: LinkState
    # 물은 후보의 수.
    candidates: int
    # 잇지 못한 까닭. 공시의 내용은 담지 않는다.
    reason: str = ""
    # 모델이 고른 감사보고서 줄의 이름과 표에서의 번호.
    target: str = ""
    target_index: int | None = None
    # 모델이 쓴 문장. 확인하지 않는다.
    text: str = ""
    findings: tuple[Finding, ...] = ()
    attempts: tuple[Attempt, ...] = ()


def link_rows(
    rule: Rule,
    statements: FilingStatements | None,
    audited: AuditedStatements | None,
    model: Model,
) -> Iterator[Link]:
    """규칙이 비교하는 표마다 짝을 찾지 못한 본문 줄을 모두 묻는다."""
    failure = ""
    for table in compared_tables(rule, statements, audited):
        if isinstance(table, Finding):
            continue
        rows = unlinked_rows(table)
        links = []
        for index in rows:
            link = _ask(table, index, model, failure)
            if link.state is LinkState.FAILED:
                # 답하지 않는 서버에 남은 줄을 되풀이해 묻지 않는다.
                failure = link.reason
            links.append(link)
        chosen = Counter(link.target_index for link in links)
        for index, link in zip(rows, links, strict=True):
            if link.target_index is None:
                yield link
            elif chosen[link.target_index] > 1:
                reason = "모델이 감사보고서의 한 줄을 여러 항목의 짝으로 골라 정하지 못함"
                yield replace(link, state=LinkState.UNCONFIRMED, reason=reason)
            else:
                found = verify_linked(table, index, table.audited[link.target_index])
                yield replace(link, findings=found)


def _ask(table: Table, index: int, model: Model, failure: str) -> Link:
    row = table.printed[index]
    # 코드가 이미 이은 줄은 후보로 내지 않는다.
    offered = [
        j
        for j, other in enumerate(table.audited)
        if any(other is left for left in table.unpaired)
        and any(cell and cell.value for cell in other.cells)
    ]
    link = Link(
        table.statement, table.scope, row.label, row.line, LinkState.UNCONFIRMED, len(offered)
    )
    if not offered:
        return replace(link, reason="감사보고서에 짝을 찾지 못한 줄이 남아 있지 않음")
    if failure:
        return replace(link, state=LinkState.FAILED, reason=failure)
    source, target = audited_titles(table.statement)
    named = places([other.label for other in table.audited])
    question = Question(
        scope=table.scope,
        source=source,
        target=target,
        item=places([other.label for other in table.printed])[index],
        candidates=tuple(named[j] for j in offered),
    )
    asked = messages(question)
    attempts: list[Attempt] = []
    for _ in range(1 + MAX_CORRECTIONS):
        try:
            reply = model.ask(asked)
        except ModelError as error:
            return replace(
                link, state=LinkState.FAILED, reason=str(error), attempts=tuple(attempts)
            )
        answer = parse(question, reply.content)
        problem = "요구한 형식의 JSON 객체가 아니거나 후보에 없는 번호를 적었다."
        attempts.append(Attempt(tuple(asked), reply, () if answer else (problem,)))
        if answer is not None:
            answered = replace(link, text=answer.explanation, attempts=tuple(attempts))
            if answer.match is None:
                return replace(answered, state=LinkState.NONE)
            j = offered[question.candidate_ids.index(answer.match)]
            label = table.audited[j].label
            return replace(answered, state=LinkState.LINKED, target=label, target_index=j)
        # 끝맺지 못한 답에는 고칠 내용이 없어 처음부터 다시 묻는다.
        if reply.finished and reply.content:
            asked = [
                *asked,
                {"role": "assistant", "content": reply.content},
                {"role": "user", "content": _FEEDBACK.format(problem=problem)},
            ]
    reason = f"모델의 답이 {len(attempts)}번 모두 확인을 통과하지 못함"
    return replace(link, reason=reason, attempts=tuple(attempts))
