"""올린 파일이 무엇인지 안에 든 것으로 가린다. 올린 이름과 확장자는 믿지 않는다."""

import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from worker.parsing.document import AuditReportOnlyError, is_document, read_document


class UploadRefused(Exception):
    """검증할 수 없는 파일. 메시지는 화면에 그대로 보여 주고 파일의 내용을 담지 않는다."""


@dataclass(frozen=True, slots=True)
class Upload:
    xbrl: Path | None = None
    body: Path | None = None
    security: Path | None = None


def classify(paths: Sequence[Path]) -> Upload:
    kinds: dict[str, Path] = {}
    for path in paths:
        kind = _kind(path)
        if kind in kinds:
            raise UploadRefused("같은 종류의 파일이 두 개입니다. 하나씩만 올려 주세요.")
        kinds[kind] = path
    if "security" in kinds and len(kinds) > 1:
        raise UploadRefused("정보보호 공시는 다른 파일과 따로 올려 주세요.")
    if "body" in kinds and "xbrl" not in kinds:
        raise UploadRefused("DART 원본 XML은 XBRL 파일과 함께 올려 주세요.")
    return Upload(**kinds)


def _kind(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
    except zipfile.BadZipFile:
        raise UploadRefused(
            "XBRL(zip), DART 원본 XML(zip), 정보보호 공시(xlsx)만 검증할 수 있습니다."
        ) from None
    if "xl/workbook.xml" in names:
        return "security"
    if any(name.endswith(".xbrl") for name in names):
        return "xbrl"
    if any(is_document(name) for name in names):
        try:
            read_document(path)
        except AuditReportOnlyError:
            raise UploadRefused(
                "감사보고서만 들어 있는 파일입니다. 사업보고서 파일을 올려 주세요."
            ) from None
        return "body"
    raise UploadRefused("XBRL이나 DART 원본 XML이 들어 있지 않은 압축 파일입니다.")
