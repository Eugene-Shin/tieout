"""항목 매핑 문제: 찾을 줄과 후보, 정답. 질문은 서비스와 같은 worker/harness/mapping.py를 쓴다."""

import re
from collections.abc import Sequence
from difflib import SequenceMatcher
from enum import StrEnum
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, model_validator

from worker.harness.mapping import Question, messages
from worker.verifier.pairing import plain_name

# 이름만으로는 무엇의 합계인지 알 수 없는 주석 줄.
_TOTAL = re.compile(
    r"(?:합|총|소)?계|총합계|합계액|총액|(?:순?장부|기말)(?:금액|가액)?|기말잔액|비?유동"
)


class Kind(StrEnum):
    # 보고서 본문의 재무제표 줄을 감사보고서에서 찾는다.
    AUDITED = "감사보고서"
    # 주석 표의 한 자리를 재무제표에서 찾는다.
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


def likeness(name: str, other: str) -> float:
    return SequenceMatcher(None, plain_name(name), plain_name(other)).ratio()


def closest(question: Question) -> str:
    """모델 없이 이름이 가장 비슷한 후보의 번호. 모델 점수와 견줄 기준으로 쓴다."""

    def rank(number: str) -> tuple[float, int]:
        name = plain_name(question.candidates[question.candidate_ids.index(number)].name)
        # 이름이 있는 주석 줄은 감사보고서처럼 이름끼리 견준다.
        if not question.context or not _TOTAL.fullmatch(plain_name(question.item.name)):
            return likeness(question.item.name, name), 0
        # 주석의 합계 줄은 이름이 아니라 표의 설명이 항목을 알려 준다. 설명에 이름이 얼마나
        # 들어 있는지 보고, 같으면 긴 이름을 고른다.
        told = plain_name(question.context)
        shared = SequenceMatcher(None, told, name, autojunk=False).find_longest_match()
        return shared.size / max(len(name), 1), len(name)

    return max(question.candidate_ids, key=rank)
