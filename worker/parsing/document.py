"""공시 원본(document.xml) 압축 파일을 열고, 표의 칸을 글자와 금액으로 읽는다."""

import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from lxml import etree

from worker.parsing.model import Period, Precision, Scope

# 압축 폭탄 방지. 대형 지주회사 사업보고서의 본문이 약 10MB다.
MAX_MEMBER_BYTES = 200 * 1024 * 1024

CELL_TAGS = ("TH", "TD", "TE", "TU")
UNIT_EXPONENT = {"원": 0, "천원": 3, "백만원": 6}

# 문서 종류 번호. 00760은 감사보고서(별도), 00761은 연결감사보고서다.
_AUDIT_REPORT = re.compile(r"/?\d+_(00760|00761)\.xml")
_AUDIT_SCOPES = {"00760": Scope.SEPARATE, "00761": Scope.CONSOLIDATED}

# 정기보고서의 문서 종류 번호.
REPORT_NAMES = {
    "11011": "사업보고서",
    "11012": "반기보고서",
    "11013": "분기보고서",
    "11014": "분기보고서",
}

# 재무제표 묶음. `{XBRL}BS_C`의 앞부분이 재무제표, C가 연결, S가 별도다. 뒤의 숫자는 표의 모양이다.
_STATEMENT_GROUP = re.compile(
    r'<TABLE-GROUP ACLASS="\{XBRL\}(BS|IS|CIS|EF|CF)(?:_([CS]))?\d*".*?</TABLE-GROUP>', re.DOTALL
)
_STATEMENT_SCOPES = {"C": Scope.CONSOLIDATED, "S": Scope.SEPARATE}
UNMARKED_SCOPE = "표에 연결·별도 표시가 없음"

# 공시 전 파일(.dsd)에는 접수번호가 없어 본문 이름이 늘 같고, 감사보고서도 같은 이름을 쓴다.
# 실제 편집기가 저장한 파일로는 아직 확인하지 못했다.
DRAFT_NAME = "contents.xml"
_FILED_NAME = re.compile(r"/?\d+\.xml")
_DOCUMENT_CODE = re.compile(r'<DOCUMENT-NAME\b[^>]*\bACODE="(\d+)"')
_COMPANY_CODE = re.compile(r'<COMPANY-NAME\b[^>]*\bAREGCIK="(\d{8})"')
_PERIOD_START = re.compile(r'\bAUNIT="PERIODFROM"[^>]*\bAUNITVALUE="(\d{4})(\d\d)(\d\d)"')
_PERIOD_END = re.compile(r'\bAUNIT="PERIODTO"[^>]*\bAUNITVALUE="(\d{4})(\d\d)(\d\d)"')

_ENCODING = re.compile(rb'<\?xml[^>]*encoding="([^"]+)"')
_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_AMOUNT = re.compile(rf"(?P<sign>[-△]?)(?P<plain>{_NUMBER})|\((?P<negative>{_NUMBER})\)")


class DocumentFormatError(ValueError):
    """공시 원본의 구조가 예상과 다르다."""


class AuditReportOnlyError(DocumentFormatError):
    """보고서 본문 없이 감사보고서만 들어 있다."""


@dataclass(frozen=True, slots=True)
class Cell:
    text: str
    # 원 단위 금액. text가 있는데 None이면 금액으로 읽지 못한 칸이다.
    value: Decimal | None


@dataclass(frozen=True, slots=True)
class StatementGroup:
    """재무제표 표 하나를 담은 묶음의 원문."""

    code: str
    # 연결·별도를 알 수 없으면 None이다.
    scope: Scope | None
    source: str
    lines_before: int


@dataclass(frozen=True, slots=True)
class Cover:
    """문서가 첫머리에 스스로 적은 것. 적혀 있지 않으면 None이다."""

    # 문서 종류 번호. 11011이 사업보고서다.
    code: str | None
    # DART 고유번호.
    company: str | None
    period: Period | None

    @property
    def audit_scope(self) -> Scope | None:
        """감사보고서면 연결인지 별도인지. 다른 문서면 None."""
        return _AUDIT_SCOPES.get(self.code or "")


def read_cover(text: str) -> Cover:
    code, company = _DOCUMENT_CODE.search(text), _COMPANY_CODE.search(text)
    start, end = _date(_PERIOD_START.search(text)), _date(_PERIOD_END.search(text))
    return Cover(
        code[1] if code else None,
        company[1] if company else None,
        Period(end, start) if end else None,
    )


def _date(match: re.Match[str] | None) -> date | None:
    try:
        return date(int(match[1]), int(match[2]), int(match[3])) if match else None
    except ValueError:
        return None


def is_document(name: str) -> bool:
    """압축 파일 안의 이름이 보고서 본문의 것인지."""
    return name == DRAFT_NAME or _FILED_NAME.fullmatch(name) is not None


def read_document(path: Path) -> tuple[str, str]:
    """OpenDART `document` 압축 파일이나 공시 전 파일에서 본문의 파일 이름과 글자를 돌려준다."""
    with zipfile.ZipFile(path) as archive:
        # 옛 공시에는 이름이 `/`로 시작하는 파일이 있다.
        # `접수번호_00760.xml`처럼 밑줄이 붙은 파일은 첨부된 감사보고서다.
        names = [n for n in archive.namelist() if is_document(n)]
        if len(names) != 1:
            raise DocumentFormatError(f"공시 본문 파일이 하나가 아니다: {len(names)}개")
        if archive.getinfo(names[0]).file_size > MAX_MEMBER_BYTES:
            raise DocumentFormatError(f"공시 본문 파일이 너무 크다: {names[0]}")
        text = _decode(archive.read(names[0]))
    if read_cover(text).audit_scope:
        raise AuditReportOnlyError("보고서 본문이 아니라 감사보고서다")
    return names[0].removeprefix("/"), text


def statement_groups(text: str) -> Iterator[StatementGroup]:
    """본문의 재무제표 묶음을 나온 순서대로 돌려준다.

    2022 사업연도까지는 연결 표에 표시가 없고(`{XBRL}BS`) 별도 표에만 `_S`가 있다. 그래서 `_S` 표가
    함께 있고 `_C` 표는 없을 때만 표시 없는 표를 연결로 읽는다. 그 밖에는 추측하지 않는다.
    """
    matches = list(_STATEMENT_GROUP.finditer(text))
    unmarked = Scope.CONSOLIDATED if {match[2] for match in matches} == {None, "S"} else None
    for match in matches:
        scope = _STATEMENT_SCOPES[match[2]] if match[2] else unmarked
        yield StatementGroup(match[1], scope, match[0], text.count("\n", 0, match.start()))


def read_audit_reports(*paths: Path) -> dict[Scope, tuple[str, str]]:
    """압축 파일들에 든 감사보고서의 파일 이름과 글자. 첨부하지 않은 공시도 있다.

    공시한 파일에는 본문과 함께 들어 있고, 공시 전 파일은 감사보고서마다 따로 있다.
    """
    reports: dict[Scope, tuple[str, str]] = {}
    for path in paths:
        with zipfile.ZipFile(path) as archive:
            for name in archive.namelist():
                attached = _AUDIT_REPORT.fullmatch(name)
                if not attached and not is_document(name):
                    continue
                if archive.getinfo(name).file_size > MAX_MEMBER_BYTES:
                    raise DocumentFormatError(f"감사보고서 파일이 너무 크다: {name}")
                text, shown = _decode(archive.read(name)), name.removeprefix("/")
                if attached:
                    reports[_AUDIT_SCOPES[attached[1]]] = shown, text
                elif scope := read_cover(text).audit_scope:
                    # 공시 전 파일은 본문도 이름이 같다.
                    kind = "감사보고서" if scope is Scope.SEPARATE else "연결감사보고서"
                    reports[scope] = f"{kind} {shown}", text
    return reports


def _decode(content: bytes) -> str:
    declared = _ENCODING.match(content)
    encoding = declared[1].decode("ascii", "replace").lower() if declared else "utf-8"
    # DART의 euc-kr 문서에는 확장 완성형 글자가 섞여 있다. 옛 공시에는 utf-8이라고 적고 실제로는
    # cp949인 문서가 있다. 글자가 하나라도 맞지 않으면 읽지 않으므로 잘못 읽은 채 넘어가지 않는다.
    for candidate in ("cp949",) if encoding == "euc-kr" else (encoding, "cp949"):
        try:
            return content.decode(candidate)
        except (UnicodeDecodeError, LookupError):
            continue
    raise DocumentFormatError(f"공시 본문의 인코딩을 읽을 수 없다: {encoding}")


def span(cell: etree._Element, name: str) -> int:
    """병합된 칸의 크기. name은 ROWSPAN이나 COLSPAN."""
    text = cell.get(name, "1")
    if not re.fullmatch(r"[1-9]\d?", text):
        raise DocumentFormatError(f"{name}을 읽을 수 없음")
    return int(text)


def read_cell(text: str, precision: Precision) -> Cell:
    if text == "-":
        return Cell(text, Decimal(0))
    match = _AMOUNT.fullmatch(text)
    if match is None:
        return Cell(text, None)
    value = Decimal((match["plain"] or match["negative"]).replace(",", ""))
    if match["sign"] or match["negative"]:
        value = -value
    return Cell(text, value.scaleb(-(precision.digits or 0)))


def cell_text(element: etree._Element) -> str:
    return " ".join("".join(str(part) for part in element.itertext()).split())
