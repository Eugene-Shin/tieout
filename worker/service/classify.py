"""올린 파일이 무엇인지 안에 든 것으로 가린다. 올린 이름과 확장자는 믿지 않는다."""

import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from worker.parsing.document import (
    REPORT_NAMES,
    AuditReportOnlyError,
    Cover,
    is_document,
    read_audit_reports,
    read_cover,
    read_document,
)
from worker.parsing.model import Period, Scope


class UploadRefused(Exception):
    """검증할 수 없는 파일. 메시지는 화면에 그대로 보여 주고 파일의 내용을 담지 않는다."""


@dataclass(frozen=True, slots=True)
class Upload:
    xbrl: Path | None = None
    body: Path | None = None
    # 본문과 따로 올린 감사보고서.
    audits: tuple[Path, ...] = ()
    security: Path | None = None
    # 본문의 첫머리.
    cover: Cover | None = None


def classify(paths: Sequence[Path]) -> Upload:
    # 한 파일에 본문과 감사보고서가 함께 들어 있을 수 있다. 감사보고서는 연결인지 별도인지로 가린다.
    kinds: dict[str | Scope, Path] = {}
    covers: list[Cover] = []
    for path in paths:
        for kind, cover in _kinds(path).items():
            if kind in kinds:
                raise UploadRefused("같은 종류의 파일이 두 개입니다. 하나씩만 올려 주세요.")
            kinds[kind] = path
            if cover:
                covers.append(cover)
    if "security" in kinds and len(kinds) > 1:
        raise UploadRefused("정보보호 공시는 다른 파일과 따로 올려 주세요.")
    xbrl, body, security = (kinds.get(kind) for kind in ("xbrl", "body", "security"))
    audits = tuple(kinds[scope] for scope in Scope if scope in kinds and kinds[scope] != body)
    if audits and body is None:
        raise UploadRefused("감사보고서는 사업보고서 파일(.dsd)과 함께 올려 주세요.")
    refuse_different([(cover.company, cover.period) for cover in covers])
    main = next((cover for cover in covers if not cover.audit_scope), None)
    return Upload(xbrl, body, audits, security, main)


def refuse_different(covers: Sequence[tuple[str | None, Period | None]]) -> None:
    """함께 올린 파일이 다른 보고서의 것이면 견주지 않는다. 적혀 있지 않은 것은 따지지 않는다."""
    periods = [period for _, period in covers if period]
    if len({company for company, _ in covers if company}) > 1:
        raise UploadRefused("함께 올린 파일에 적힌 회사가 서로 다릅니다.")
    # 시작일은 적지 않은 문서가 있을 수 있어 따로 본다.
    starts = {period.start for period in periods if period.start}
    if len(starts) > 1 or len({period.end for period in periods}) > 1:
        raise UploadRefused("함께 올린 파일에 적힌 사업연도가 서로 다릅니다.")


def _kinds(path: Path) -> dict[str | Scope, Cover | None]:
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
    except zipfile.BadZipFile:
        raise UploadRefused(
            "XBRL(zip), DART 편집기 파일(.dsd), DART 원본 XML(zip), 정보보호 공시(xlsx)만 "
            "검증할 수 있습니다."
        ) from None
    if "xl/workbook.xml" in names:
        return {"security": None}
    if any(name.endswith(".xbrl") for name in names):
        return {"xbrl": None}
    if not any(is_document(name) for name in names):
        raise UploadRefused("XBRL이나 DART 문서가 들어 있지 않은 압축 파일입니다.")
    found: dict[str | Scope, Cover | None] = {
        scope: read_cover(text) for scope, (_, text) in read_audit_reports(path).items()
    }
    try:
        main = read_cover(read_document(path)[1])
    except AuditReportOnlyError:
        return found
    if main.code not in REPORT_NAMES:
        raise UploadRefused("사업보고서나 감사보고서가 아닌 DART 문서입니다.")
    return found | {"body": main}
