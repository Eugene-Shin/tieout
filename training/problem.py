"""학습 문제: 합계 하나를 검증한 표와 정답. 정답은 오류 주입기가 정한다.

모델에 보내는 입력은 서비스와 같다. 표와 프롬프트는 worker의 것을 그대로 쓴다.
"""

from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path

from worker.harness import prompt
from worker.verifier.error_cause import ErrorCause as Cause
from worker.verifier.table import Line, SumTable

__all__ = ["Cause", "Line", "Problem", "load_problems", "save_problems"]


class Problem(SumTable):
    id: str
    corp_code: str
    rcept_no: str
    cause: Cause = Cause.NONE
    row: str | None = None
    # 두 행의 이름이 뒤바뀐 경우 나머지 한 행.
    partner: str | None = None
    # 오류를 심기 전의 값.
    original: Decimal | None = None
    # 값을 바꾼 행. 원인이 목록에 없으면 정답 행(row)이 없어 따로 적는다.
    changed: str | None = None
    # 오류를 둘 심은 표에서 코드가 설명하지 못하는 쪽의 바꾼 행.
    second: str | None = None

    @property
    def rows(self) -> tuple[str, ...]:
        """정답으로 받는 행."""
        return tuple(row for row in (self.row, self.partner) if row is not None)

    def messages(self) -> list[dict[str, str]]:
        return prompt.messages(self)


def load_problems(path: Path) -> tuple[Problem, ...]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return tuple(Problem.model_validate_json(line) for line in lines if line)


def save_problems(path: Path, problems: Sequence[Problem]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(f"{problem.model_dump_json()}\n" for problem in problems)
    path.write_text(text, encoding="utf-8")
