from decimal import Decimal
from pathlib import Path

import pytest

from tests.kisa_builder import HEADER, build
from worker.parsing.kisa import (
    CERTIFICATES,
    INVESTMENT_RATIO,
    IT_STAFF,
    STAFF_RATIO,
    KisaFormatError,
    load_disclosures,
)

ROW = (2026.0, "가나다", 2000.0, 164.0, 8.2, 40.0, 3.0, 7.5)


def test_reads_numbers_as_shown_with_their_row(tmp_path: Path) -> None:
    blank = (2025.0, "라마바", 0.0, 0.0, 0.0, "", None, "")
    first, second = load_disclosures(build(tmp_path / "k.xlsx", [ROW, blank]))

    assert (first.year, first.values[INVESTMENT_RATIO]) == (2026, Decimal("8.2"))
    assert (first.location.file, first.location.line) == ("k.xlsx", 2)
    assert first.location.context_id == "2025_2026"
    assert second.location.line == 3
    # 0과 빈칸을 구분한다.
    assert second.values[INVESTMENT_RATIO] == 0
    assert second.values[IT_STAFF] is None
    assert second.values[STAFF_RATIO] is None


def test_rejects_a_file_without_a_known_column(tmp_path: Path) -> None:
    header = [name for name in HEADER if name != STAFF_RATIO]
    with pytest.raises(KisaFormatError, match="비율"):
        load_disclosures(build(tmp_path / "k.xlsx", [], header))


@pytest.mark.parametrize(
    ("row", "message"),
    [
        ((*ROW[:4], "8.2%", *ROW[5:]), "2행 투자현황_비율.*숫자가 아니다"),
        ((None, *ROW[1:]), "공시연도가 비어 있다"),
    ],
)
def test_rejects_unreadable_cells(
    tmp_path: Path, row: tuple[str | float | None, ...], message: str
) -> None:
    with pytest.raises(KisaFormatError, match=message):
        load_disclosures(build(tmp_path / "k.xlsx", [row]))


def test_rejects_a_file_that_is_not_excel(tmp_path: Path) -> None:
    path = tmp_path / "k.xlsx"
    path.write_text("아님")
    with pytest.raises(KisaFormatError, match="Excel"):
        load_disclosures(path)


def test_reads_certificates_as_written(tmp_path: Path) -> None:
    rows = [(*ROW, "ISMS\nISO 27001"), (*ROW, " "), ROW]
    first, second, third = load_disclosures(build(tmp_path / "k.xlsx", rows))
    assert first.certificates == "ISMS\nISO 27001"
    # 빈칸은 "해당사항 없음"과 다르다.
    assert (second.certificates, third.certificates) == (None, None)


def test_rejects_a_file_without_certificates(tmp_path: Path) -> None:
    header = [name for name in HEADER if name != CERTIFICATES]
    with pytest.raises(KisaFormatError, match="인증"):
        load_disclosures(build(tmp_path / "k.xlsx", [], header))
