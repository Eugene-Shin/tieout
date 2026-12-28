"""검증 한 건의 단계별 기록. 화면의 근거 패널과 감사 추적이 이 기록을 읽는다.

단계마다 두 가지로 나눠 적는다. facts는 무엇을 했는지(규칙 버전, 모델, 건수, 걸린 시간)이고,
content는 공시에서 온 것(항목 이름, 금액, 질문과 답)이다. 제출 전 파일은 content를 받자마자 버린다.
"""

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4


class Trace:
    def __init__(self, *, private: bool = False) -> None:
        self.id = uuid4().hex
        self.private = private
        self._started_at = datetime.now(UTC).isoformat(timespec="seconds")
        self._steps: list[dict[str, Any]] = []

    def add(self, name: str, facts: Mapping[str, Any], content: Mapping[str, Any]) -> None:
        step = {"name": name, "facts": dict(facts)}
        if not self.private:
            step["content"] = dict(content)
        self._steps.append(step)

    def dumps(self) -> str:
        record = {
            "id": self.id,
            "private": self.private,
            "started_at": self._started_at,
            "steps": self._steps,
        }
        # 금액은 자릿수를 잃지 않게 글자로 적는다.
        return json.dumps(record, ensure_ascii=False, indent=1, default=str)

    def save(self, folder: Path) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{self.id}.json"
        path.write_text(f"{self.dumps()}\n", encoding="utf-8")
        return path
