"""KISA 정보보호 공시 종합 포털의 "공시정보 다운로드" Excel 파서. 값은 원문 그대로 담는다."""

import warnings
import zipfile
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from worker.parsing.model import SourceLocation

YEAR = "공시연도(yyyy)"
IT_INVESTMENT = "투자현황_정보기술부문 투자액(A)"
SECURITY_INVESTMENT = "투자현황_정보보호부문 투자액(B)"
INVESTMENT_RATIO = "투자현황_비율(B/A)"
IT_STAFF = "인력현황_정보기술부문 인력(C)"
SECURITY_STAFF = "인력현황_정보보호부문 인력(D)"
STAFF_RATIO = "인력현황_비율(D/C)"
CERTIFICATES = "정보보호 관련 인증·점검·평가 등에 관한 사항"
NUMBERS = (
    IT_INVESTMENT,
    SECURITY_INVESTMENT,
    INVESTMENT_RATIO,
    IT_STAFF,
    SECURITY_STAFF,
    STAFF_RATIO,
)


class KisaFormatError(ValueError):
    """내려받은 파일이 알고 있는 형식과 다르다."""


@dataclass(frozen=True, slots=True)
class SecurityDisclosure:
    year: int
    # None은 빈칸. 0과 다르다.
    values: dict[str, Decimal | None]
    location: SourceLocation
    # 인증 칸에 자유롭게 쓴 글. None은 빈칸이고 "해당사항 없음"과 다르다.
    certificates: str | None = None


def load_disclosures(path: Path) -> tuple[SecurityDisclosure, ...]:
    """첫 시트의 모든 행을 읽는다. 위치의 line은 Excel 행 번호다."""
    try:
        with warnings.catch_warnings():
            # 포털 파일에는 기본 서식이 없어 openpyxl이 매번 경고한다.
            warnings.filterwarnings("ignore", message="Workbook contains no default style")
            sheet = load_workbook(path, read_only=True, data_only=True).worksheets[0]
    except (InvalidFileException, zipfile.BadZipFile, KeyError) as error:
        raise KisaFormatError(f"{path.name}: Excel 파일로 읽을 수 없다") from error
    rows = sheet.iter_rows(values_only=True)
    header = list(next(rows, ()))
    missing = [name for name in (YEAR, *NUMBERS, CERTIFICATES) if name not in header]
    if missing:
        raise KisaFormatError(f"{path.name}: 열이 없다: {', '.join(missing)}")

    disclosures: list[SecurityDisclosure] = []
    for line, row in enumerate(rows, 2):
        cells = dict(zip(header, row, strict=False))
        year = _number(cells[YEAR], path, line, YEAR)
        if year is None:
            raise KisaFormatError(f"{path.name} {line}행: 공시연도가 비어 있다")
        disclosures.append(
            SecurityDisclosure(
                year=int(year),
                values={name: _number(cells[name], path, line, name) for name in NUMBERS},
                location=SourceLocation(path.name, line, sheet.title),
                certificates=str(cells.get(CERTIFICATES) or "").strip() or None,
            )
        )
    return tuple(disclosures)


def _number(cell: object, path: Path, line: int, column: str) -> Decimal | None:
    if cell is None or cell == "":
        return None
    if isinstance(cell, bool) or not isinstance(cell, int | float):
        raise KisaFormatError(f"{path.name} {line}행 {column}: 숫자가 아니다")
    # float를 그대로 넘기면 8.2가 8.199999…가 된다. 표시된 숫자를 쓴다.
    return Decimal(repr(cell))
