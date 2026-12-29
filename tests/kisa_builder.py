"""KISA 포털 Excel과 같은 열을 가진 작은 합성 파일을 만든다."""

from collections.abc import Sequence
from pathlib import Path

from openpyxl import Workbook

from worker.parsing.kisa import CERTIFICATES, NUMBERS, YEAR

HEADER = (YEAR, "기업명", *NUMBERS, CERTIFICATES)
type Cell = str | int | float | None


def build(path: Path, rows: Sequence[Sequence[Cell]], header: Sequence[str] = HEADER) -> Path:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "2025_2026"
    for row in (header, *rows):
        sheet.append(list(row))
    book.save(path)
    return path
