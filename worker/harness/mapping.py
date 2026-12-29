"""이름이 다른 두 줄을 잇는 질문과 답의 형식. 학습(training/)과 서비스가 함께 쓴다.

후보는 코드가 추리고 모델은 번호 하나나 "해당 없음"만 고른다. 금액은 보여 주지 않는다. 모델이
고른 짝이 맞는지 코드가 금액으로 따로 확인할 수 있어야 하기 때문이다.
문장을 바꾸면 학습한 모델에 처음 보는 입력이 들어가므로 다시 학습해야 한다.
"""

from collections.abc import Sequence
from datetime import date
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, StrictStr, ValidationError

from worker.harness.prompt import SYSTEM_PROMPT, as_text, read_json
from worker.parsing.body import Statement
from worker.parsing.model import Scope
from worker.parsing.notes import NoteTable, read_period
from worker.verifier.note_link import NoteSpot
from worker.verifier.pairing import plain_name
from worker.verifier.section import sections

_TASK = """한 상장사의 {scope} 재무제표 항목 하나를 두 문서에서 찾아 잇는다. \
같은 항목이라도 문서마다 이름을 다르게 적는다. \
아래 "찾을 줄"과 같은 금액을 적은 항목을 후보에서 하나 고른다.

- 이름이 비슷해도 구역, 유동·비유동, 증가·감소, 취득·처분이나 담은 범위가 다르면 다른 항목이다.
- 후보에 같은 항목이 없을 수 있다. 그러면 가장 비슷한 것을 고르지 말고 null로 답한다.
- 금액은 코드가 따로 확인하므로 보여 주지 않는다.

찾을 줄({source}):
{item}

후보({target}):
{candidates}

필요한 단서만 확인하고 짧게 생각한 뒤 답한다.
출력 형식: {{"match": "<후보 번호>" 또는 null, "explanation": "<근거 한 문장>"}}"""


_LONGEST_CONTEXT = 120


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class Place(_Frozen):
    """문서에 적힌 줄 하나."""

    name: str
    # 유동자산, 투자활동처럼 그 줄이 속한 구역. 구역을 나누지 않는 표는 비어 있다.
    section: str = ""
    # 바로 위 줄의 이름.
    above: str = ""


class Question(_Frozen):
    scope: Scope
    # 줄과 후보가 실린 문서와 표의 이름.
    source: str
    target: str
    item: Place
    candidates: tuple[Place, ...]
    # 주석 표에서 금액이 적힌 열의 이름. 기간만 적힌 열이면 비어 있다.
    column: str = ""
    # 주석 표처럼 줄 이름만으로 무엇의 금액인지 알 수 없을 때 표의 설명.
    context: str = ""

    @property
    def candidate_ids(self) -> tuple[str, ...]:
        return tuple(candidate_id(index) for index in range(len(self.candidates)))


class MappingAnswer(_Frozen):
    # None은 "해당 없음".
    match: StrictStr | None
    explanation: Annotated[str, BeforeValidator(as_text)] = ""


def candidate_id(index: int) -> str:
    return f"C{index + 1:02d}"


def audited_titles(statement: Statement) -> tuple[str, str]:
    """본문의 줄을 감사보고서에서 찾을 때 질문에 적는 두 표의 이름."""
    return f"보고서 본문의 {statement}", f"감사보고서의 {statement}"


def note_question(
    spot: NoteSpot,
    fiscal_end: date,
    scope: Scope,
    statement: Statement,
    labels: Sequence[str],
    offered: Sequence[int],
) -> Question:
    """주석 표의 한 자리를 본문 재무제표에서 찾는 질문. labels는 재무제표의 모든 줄 이름이다."""
    amount, table = spot.amounts[0], spot.table
    column = _joined(table.columns[amount.column], fiscal_end)
    name = _joined(amount.row.labels, fiscal_end)
    index = table.rows.index(amount.row)
    above = next((text for text in reversed(table.rows[index - 1].labels) if text), "")
    named = places(labels)
    return Question(
        scope=scope,
        source=f"{scope} 주석의 표",
        target=f"보고서 본문의 {statement}",
        # 줄에는 기간만 적고 항목을 열로 나눈 표가 있다.
        item=Place(
            name=name or column or "금액",
            section=amount.position.section,
            above=above if index else "",
        ),
        candidates=tuple(named[i] for i in offered),
        column=column if name else "",
        context=_table_context(table),
    )


def _joined(names: Sequence[str], fiscal_end: date) -> str:
    """병합한 칸은 같은 이름이 되풀이된다. 기간은 금액과 함께 코드가 확인하므로 뺀다."""
    kept = [n for n in names if n and read_period(n, fiscal_end) is None]
    return " / ".join(dict.fromkeys(kept))


def _table_context(table: NoteTable) -> str:
    """표 바로 앞의 설명. 설명에 문단 전체가 붙은 공시가 있어 표에 가까운 뒷부분만 쓴다."""
    heading = table.heading[:40]
    subject = table.subject[-_LONGEST_CONTEXT:]
    return subject if heading in subject else f"{heading} / {subject}"


def places(labels: Sequence[str]) -> tuple[Place, ...]:
    """표의 모든 줄 이름을 위에서부터 받아 줄마다 구역과 바로 위 줄을 붙인다."""
    named = sections([plain_name(label) for label in labels])
    return tuple(
        Place(name=label, section=section, above=above)
        for label, section, above in zip(labels, named, ("", *labels[:-1]), strict=True)
    )


def messages(question: Question) -> list[dict[str, str]]:
    item = question.item
    described = [("이름", item.name), ("구역", item.section), ("바로 위 줄", item.above)]
    described += [("열", question.column), ("표의 설명", question.context)]
    prompt = _TASK.format(
        scope=question.scope,
        source=question.source,
        target=question.target,
        item="\n".join(f"- {title}: {text}" for title, text in described if text),
        candidates=_table(question),
    )
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]


def parse(question: Question, content: str) -> MappingAnswer | None:
    """후보에 없는 번호는 형식을 어긴 답으로 본다."""
    try:
        answer = MappingAnswer.model_validate(read_json(content))
    except (ValueError, ValidationError, RecursionError):
        return None
    return answer if answer.match in (None, *question.candidate_ids) else None


def _table(question: Question) -> str:
    rows: list[tuple[str, ...]] = [("번호", "구역", "바로 위 줄", "이름"), ("---",) * 4]
    for number, place in zip(question.candidate_ids, question.candidates, strict=True):
        cells = (place.section, place.above, place.name)
        rows.append((number, *(cell.replace("|", "/") or "-" for cell in cells)))
    return "\n".join(f"| {' | '.join(row)} |" for row in rows)
