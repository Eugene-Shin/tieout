"""문항의 자료형과 읽기. 문항은 build.py가 만들고 run.py와 grade.py가 읽는다."""

from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

QUESTIONS_FILE = Path(__file__).with_name("questions.jsonl")


class Kind(StrEnum):
    MAPPING = "항목 매핑"
    CAUSE = "원인 설명"
    VERDICT = "판정 등급"


class Cause(StrEnum):
    UNIT = "단위 착오"
    PRIOR = "전기 수치 복사"
    TRANSPOSED = "자릿수 전치"
    SIGN = "부호 오류"
    SCOPE = "연결·별도 혼용"
    NONE = "오류 없음"


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class RowsAnswer(_Strict):
    """순서는 채점하지 않는다. 맞는 행이 없으면 빈 목록."""

    kind: Literal["rows"] = "rows"
    rows: tuple[str, ...]


class CauseAnswer(_Strict):
    kind: Literal["cause"] = "cause"
    cause: Cause
    row: str | None


class VerdictAnswer(_Strict):
    kind: Literal["verdict"] = "verdict"
    verdict: str


Answer = Annotated[RowsAnswer | CauseAnswer | VerdictAnswer, Field(discriminator="kind")]


class Question(_Strict):
    id: str
    kind: Kind
    company: str
    prompt: str
    # 프롬프트에 나온 행 번호. 없는 행을 인용했는지 확인한다.
    row_ids: tuple[str, ...]
    # 이 중 하나와 같으면 정답이다. 같은 뜻의 답이 둘 이상인 문항이 있다.
    accept: Annotated[tuple[Answer, ...], Field(min_length=1)]
    # 정답을 원문에서 확인하는 데 필요한 정보. 모델에는 보내지 않는다.
    source: dict[str, Any]


def load_questions(path: Path = QUESTIONS_FILE) -> tuple[Question, ...]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return tuple(Question.model_validate_json(line) for line in lines if line)
