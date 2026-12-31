"""공시 원본의 줄이 어느 절에 있는지. DART 화면에는 줄 번호가 없어 목차의 이름으로 찾아간다."""

import re
from bisect import bisect
from collections.abc import Iterator, Mapping
from dataclasses import dataclass

from worker.parsing.model import SourceLocation

_TITLE = re.compile(r"<TITLE[^>]*>(.*?)</TITLE>", re.DOTALL)


@dataclass(frozen=True, slots=True)
class Sections:
    file: str
    # (제목이 있는 줄, 제목). DART 목차와 글자까지 같다.
    titles: tuple[tuple[int, str], ...]
    # XBRL의 (항목 이름, context)가 공시 원본에서 적힌 줄.
    cells: Mapping[tuple[str, str], int]

    def of(self, location: SourceLocation) -> str:
        """예: `4-3. 자본변동표`. 알 수 없으면 빈 글자."""
        line: int | None = location.line
        if location.file != self.file:
            line = self.cells.get((location.concept, location.context_id))
        if line is None:
            return ""
        index = bisect(self.titles, line, key=lambda title: title[0])
        return self.titles[index - 1][1] if index else ""


def read_titles(text: str) -> tuple[tuple[int, str], ...]:
    return tuple(_titles(text))


def _titles(text: str) -> Iterator[tuple[int, str]]:
    line, last = 1, 0
    for title in _TITLE.finditer(text):
        line += text.count("\n", last, title.start())
        last = title.start()
        if name := " ".join(re.sub(r"<[^>]+>", "", title[1]).split()):
            yield line, name
