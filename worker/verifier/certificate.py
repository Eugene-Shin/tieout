"""정보보호 공시의 인증 유효기간 검증. 기간의 길이와, 공시대상연도에 유효했는지를 본다."""

import re
from collections.abc import Iterable, Iterator
from datetime import date
from decimal import Decimal

from worker.parsing.certificate import Entry, read_entries
from worker.parsing.kisa import CERTIFICATES, SecurityDisclosure
from worker.verifier.finding import Cause, Evidence, Finding, Recalculation, Verdict
from worker.verifier.rule import Check, Rule

_YEARS = 3
_TOLERANCE_DAYS = 3
_BULLET = re.compile(r"^[^\w(]*(?:[oOㅇ]\s+)?(?:\d+[.)]\s*)?")
_BEFORE_PERIOD = re.compile(r"[\s(\[]*(?:유효\s*기[간한])?[\s:(\[]*$")


def verify_certificates(
    disclosures: Iterable[SecurityDisclosure], rule: Rule
) -> tuple[Finding, ...]:
    """기간이 적힌 인증마다 판정 하나. 기간을 읽지 못한 인증은 공시마다 한 번에 모아 남긴다."""
    return tuple(
        finding
        for disclosure in disclosures
        # 공시 기한은 매년 6월 30일이다. 공시연도만 있고 공시일은 파일에 없다.
        if rule.is_valid_on(date(disclosure.year, 6, 30))
        for finding in _verify(disclosure, rule)
    )


def _verify(disclosure: SecurityDisclosure, rule: Rule) -> Iterator[Finding]:
    if disclosure.certificates is None:
        yield _not_verifiable(disclosure, rule, "빈칸이 있음", (CERTIFICATES,))
        return
    unread: list[str] = []
    for entry in read_entries(disclosure.certificates):
        if rule.check is Check.KISA_CERTIFICATE_LENGTH:
            if not entry.is_isms:
                continue
            finding = _length(disclosure, rule, entry)
        else:
            finding = _year(disclosure, rule, entry)
        if finding is None:
            unread.append(f"{_label(entry)} 유효기간")
        else:
            yield finding
    if unread:
        reason = "유효기간의 시작일과 만료일을 읽을 수 없는 인증이 있음"
        yield _not_verifiable(disclosure, rule, reason, tuple(unread))


def _length(disclosure: SecurityDisclosure, rule: Rule, entry: Entry) -> Finding | None:
    if entry.start is None or entry.end is None or not entry.has_days:
        return None
    due = _add_years(entry.start, _YEARS)
    difference = (entry.end - due).days
    result = Recalculation(
        reported=Decimal((entry.end - entry.start).days),
        computed=Decimal((due - entry.start).days),
        difference=Decimal(difference),
        tolerance=Decimal(_TOLERANCE_DAYS),
        expression=(
            f"{entry.start} + {_YEARS}년 = {due}, 적힌 만료일 {entry.end}, 차이 {difference}일"
        ),
    )
    if abs(difference) <= _TOLERANCE_DAYS:
        return _checked(disclosure, rule, entry, result, "유효기간이 3년임", None)
    return _checked(disclosure, rule, entry, result, "유효기간이 3년이 아님", Cause.PERIOD)


def _year(disclosure: SecurityDisclosure, rule: Rule, entry: Entry) -> Finding | None:
    if entry.start is None or entry.end is None or entry.end < entry.start:
        return None
    first, last = date(disclosure.year - 1, 1, 1), date(disclosure.year - 1, 12, 31)
    overlap = max((min(entry.end, last) - max(entry.start, first)).days + 1, 0)
    result = Recalculation(
        reported=Decimal(overlap),
        # 하루라도 겹쳐야 한다.
        computed=Decimal(1),
        difference=Decimal(overlap - 1),
        tolerance=Decimal(0),
        expression=(
            f"공시대상연도 {first}~{last}과 유효기간 {entry.start}~{entry.end}이 "
            f"겹치는 날 {overlap}일"
        ),
    )
    if overlap:
        return _checked(disclosure, rule, entry, result, "공시대상연도에 유효한 인증임", None)
    reason = (
        "공시대상연도가 끝난 뒤에 시작된 인증임"
        if entry.start > last
        else "공시대상연도가 되기 전에 만료된 인증임"
    )
    return _checked(disclosure, rule, entry, result, reason, Cause.PERIOD)


def _add_years(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        # 2월 29일
        return day.replace(year=day.year + years, day=28)


def _label(entry: Entry) -> str:
    return _BEFORE_PERIOD.sub("", _BULLET.sub("", entry.name))


def _checked(
    disclosure: SecurityDisclosure,
    rule: Rule,
    entry: Entry,
    result: Recalculation,
    reason: str,
    cause: Cause | None,
) -> Finding:
    label = _label(entry)
    return Finding(
        rule_id=rule.id,
        rule_version=rule.version,
        # 이 규칙에는 "오류"를 확정할 A·B등급 근거가 없다.
        verdict=Verdict.POSSIBLE if cause else Verdict.CONSISTENT,
        statement=_statement(disclosure),
        scope=None,
        period=None,
        total_concept=CERTIFICATES,
        total_label=label,
        reason=reason,
        recalculation=result,
        evidence=(
            Evidence(
                CERTIFICATES,
                f"{label} {entry.written}",
                Decimal(1),
                result.reported,
                disclosure.location,
            ),
        ),
        cause=cause,
    )


def _not_verifiable(
    disclosure: SecurityDisclosure, rule: Rule, reason: str, missing: tuple[str, ...]
) -> Finding:
    return Finding(
        rule_id=rule.id,
        rule_version=rule.version,
        verdict=Verdict.NOT_VERIFIABLE,
        statement=_statement(disclosure),
        scope=None,
        period=None,
        total_concept=CERTIFICATES,
        total_label=CERTIFICATES,
        reason=reason,
        missing=missing,
    )


def _statement(disclosure: SecurityDisclosure) -> str:
    return f"{disclosure.year}년 정보보호 공시 인증"
