"""항목 매핑 문제: 찾을 줄과 후보, 정답. 질문은 서비스와 같은 worker/harness/mapping.py를 쓴다."""

from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, model_validator

from worker.harness.mapping import Question, messages


class Kind(StrEnum):
    # 보고서 본문의 재무제표 줄을 감사보고서에서 찾는다.
    AUDITED = "감사보고서"
    # 주석 표의 합계 줄을 재무제표에서 찾는다.
    NOTE = "주석"


class MappingProblem(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    corp_code: str
    rcept_no: str
    kind: Kind
    question: Question
    # 정답 후보의 번호. None은 "해당 없음".
    match: str | None

    @model_validator(mode="after")
    def _is_answerable(self) -> Self:
        if self.match not in (None, *self.question.candidate_ids):
            raise ValueError(f"{self.id}: 정답이 후보에 없다")
        return self

    def messages(self) -> list[dict[str, str]]:
        return messages(self.question)


def load_mapping(path: Path) -> tuple[MappingProblem, ...]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return tuple(MappingProblem.model_validate_json(line) for line in lines if line)


def save_mapping(path: Path, problems: Sequence[MappingProblem]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(f"{problem.model_dump_json()}\n" for problem in problems)
    path.write_text(text, encoding="utf-8")
