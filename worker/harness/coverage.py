"""코드가 찾지 못한 큰 줄 묶음을 모델이 이름만 보고 고르게 하고, 금액은 코드가 확인한다.

모델에는 금액을 보여 주지 않는다. 그래야 두 기간의 합이 맞은 것이 이름과 따로 얻은 근거가 된다.
판정은 바꾸지 않는다. 학습에는 쓰지 않는 질문이다.
"""

from collections.abc import Sequence
from dataclasses import replace

from pydantic import BaseModel, ConfigDict, StrictStr, ValidationError

from worker.harness.explain import Explanation, Model, State, converse, failed
from worker.harness.prompt import SYSTEM_PROMPT, read_json
from worker.verifier.coverage import CoverageLine, CoverageTable, CoverageTables
from worker.verifier.finding import Finding
from worker.verifier.grouping import MAX_LINES, Group

# 코드가 확인할 묶음의 가장 큰 줄 수.
_MOST_LINES = 12
# 금액을 알려 주지 않으므로 여러 번 되돌려도 새로 알 수 있는 것이 적다.
_CORRECTIONS = 1

_TASK = """한 상장사의 {scope} {statement}가 보고서 본문과 감사보고서에 다르게 적혀 있다. \
아래는 서로 금액이 맞는 짝이 없는 줄이다. 금액은 일부러 보여 주지 않는다.

보고서 본문:
{printed}

감사보고서:
{audited}

본문의 {target} "{label}"은 감사보고서와 금액이 다르다. 한 문서가 여러 항목을 한 줄로 합쳤거나 \
다르게 나눠 적었을 수 있다. 줄 이름의 뜻을 보고, 본문에서 고른 줄의 합과 감사보고서에서 고른 줄의 \
합이 같아질 묶음을 고른다.
- 본문에서는 {target}을 꼭 넣고, 감사보고서에서는 한 줄 이상 고른다.
- 두 문서에서 합쳐 {least}줄 이상 {most}줄 이하로 고른다. 더 작은 묶음은 코드로 찾아 봤지만 없었다.
- 합계와 그 세부 항목을 한 문서에서 함께 고르지 않는다.
- 답한 줄의 당기와 전기 합은 코드가 확인한다.
- 이름으로 볼 때 그런 묶음이 없으면 printed와 audited를 모두 빈 목록으로 적는다.

짧게 생각한 뒤 답한다.
출력 형식: {{"printed": ["<본문 줄 번호>"], "audited": ["<감사보고서 줄 번호>"], \
"explanation": "<근거 한 문장>"}}"""


class _Answer(BaseModel):
    model_config = ConfigDict(frozen=True)

    printed: tuple[StrictStr, ...]
    audited: tuple[StrictStr, ...]
    explanation: str = ""


class CoverageExplainer:
    """같은 줄의 당기와 전기 지적에는 한 번만 묻는다."""

    def __init__(self, tables: CoverageTables, model: Model) -> None:
        self._tables, self._model = tables, model
        self._asked: dict[tuple[str, int], Explanation] = {}

    def __call__(self, finding: Finding) -> Explanation | None:
        """모델에 물을 지적이 아니면 None."""
        found = self._tables.of(finding)
        if found is None:
            return None
        key = (finding.statement, finding.evidence[0].location.line)
        if key not in self._asked:
            group, result = choose(found.table, self._model)
            coverage = found.coverage(group) if group else None
            self._asked[key] = replace(result, coverage=coverage)
        return self._asked[key]


def choose(table: CoverageTable, model: Model) -> tuple[Group | None, Explanation]:
    if table.is_searched:
        return None, Explanation(State.UNCONFIRMED, "합칠 수 있는 다른 줄이 없음")
    groups: list[Group] = []

    def check(content: str) -> tuple[_Answer | None, tuple[str, ...]]:
        answer = _parse(content)
        if answer is None:
            return None, ("요구한 형식의 JSON 객체가 아니다.",)
        if not answer.printed and not answer.audited:
            return answer, ()
        if problems := _problems(table, answer):
            return answer, problems
        group = table.chosen(*_indexes(table, answer))
        if group is None:
            return answer, (
                "고른 줄을 더해도 두 문서의 당기나 전기 합이 다르거나, 맞는 묶음이 여럿이다.",
            )
        groups.append(group)
        return answer, ()

    answer, attempts, failure = converse(messages(table), model, check, _CORRECTIONS)
    if answer is None:
        return None, failed(attempts, failure)
    if not groups:
        reason = "모델이 합칠 줄을 찾지 못함"
        return None, Explanation(
            State.UNCONFIRMED, reason, text=answer.explanation, attempts=attempts
        )
    return groups[0], Explanation(State.POSSIBLE, text=answer.explanation, attempts=attempts)


def messages(table: CoverageTable) -> list[dict[str, str]]:
    prompt = _TASK.format(
        scope=table.scope,
        statement=table.statement,
        printed=_listed("P", table.printed),
        audited=_listed("A", table.audited),
        target=_ids("P", table.printed)[table.target],
        label=table.printed[table.target].label,
        least=MAX_LINES + 1,
        most=_MOST_LINES,
    )
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]


def _parse(content: str) -> _Answer | None:
    try:
        return _Answer.model_validate(read_json(content))
    except (ValueError, ValidationError, RecursionError):
        return None


def _problems(table: CoverageTable, answer: _Answer) -> tuple[str, ...]:
    mine, theirs = _ids("P", table.printed), _ids("A", table.audited)
    chosen = (*answer.printed, *answer.audited)
    problems = []
    invented = [row for row in answer.printed if row not in mine]
    invented += [row for row in answer.audited if row not in theirs]
    if invented:
        problems.append(f"그 문서에 없는 줄을 적었다: {', '.join(invented)}")
    if mine[table.target] not in answer.printed:
        problems.append(f"printed에 {mine[table.target]}이 없다.")
    if not answer.audited:
        problems.append("audited가 비어 있다.")
    if len(chosen) > _MOST_LINES or len(set(chosen)) < len(chosen):
        problems.append(f"줄이 {_MOST_LINES}개를 넘거나 같은 줄을 두 번 적었다.")
    return tuple(problems)


def _indexes(table: CoverageTable, answer: _Answer) -> tuple[list[int], list[int]]:
    mine, theirs = _ids("P", table.printed), _ids("A", table.audited)
    return (
        sorted(mine.index(row) for row in answer.printed),
        sorted(theirs.index(row) for row in answer.audited),
    )


def _ids(letter: str, lines: Sequence[CoverageLine]) -> list[str]:
    return [f"{letter}{number:02d}" for number in range(1, len(lines) + 1)]


def _listed(letter: str, lines: Sequence[CoverageLine]) -> str:
    return "\n".join(
        f"- {number} {f'[{line.section}] ' if line.section else ''}{line.label}"
        for number, line in zip(_ids(letter, lines), lines, strict=True)
    )
