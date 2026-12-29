"""정보보호 공시의 인증 칸에서 인증 이름과 유효기간을 읽는다. 자유롭게 쓴 글이라 줄 단위로 본다."""

import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import date

_DATE = r"['’‘`]?(\d{4}|\d{2})\s*[.\-/년]\s*(\d{1,2})(?:\s*[.\-/월]\s*(\d{1,2}))?\s*[.일]?"
_PERIOD = re.compile(rf"(?<!\d){_DATE}\s*(?:부터|~|∼|～|–|-)\s*{_DATE}(?!\d)")
_NONE = re.compile(r"\W*(?:(?:해당\s*사항|해당)?\s*없음)?\W*")
_ISMS = re.compile(r"(?<![A-Za-z-])ISMS")
_ISMS_KOREAN = re.compile(
    r"(?<!개인)정보보호\s*관리\s*체계|정보보호\s*및\s*개인\s*정보(?:보호)?\s*관리\s*체계"
)
_OTHER = re.compile(r"ISO|IEC|27\d{3}|PCI|TISAX|준비도|클라우드|cloud|CSAP|CSA|PIMS|SOC", re.I)
# 유효기간이 3년으로 정해지지 않은 것.
_NOT_THREE_YEARS = re.compile(r"예비\s*인증|관리\s*등급")
# 이 말이 붙은 기간은 인증의 유효기간이 아니라 일한 기간이다.
_WORK = re.compile(r"컨설팅|심사|구축")
_FILLER = re.compile(r"인증|유효|기간|기한")


@dataclass(frozen=True, slots=True)
class Entry:
    """인증 칸의 한 줄. 한 줄에 기간이 여럿이면 기간마다 하나."""

    name: str
    # 원문에 적힌 기간. 없으면 None.
    written: str | None
    # 기간이 없거나 없는 날짜면 None. 달까지만 적었으면 그달의 첫날과 마지막 날.
    start: date | None
    end: date | None
    # 시작과 끝이 모두 날짜까지 적혔는지.
    has_days: bool
    is_isms: bool


def read_entries(text: str) -> tuple[Entry, ...]:
    """해당사항이 없다고 적었으면 빈 결과. 빈칸은 부르는 쪽에서 가려야 한다."""
    if not text.strip():
        raise ValueError("인증 칸이 빈칸이다")
    if _NONE.fullmatch(text):
        return ()
    entries: list[Entry] = []
    for line in filter(None, map(str.strip, text.splitlines())):
        at = 0
        for match in _PERIOD.finditer(line):
            name = line[at : match.start()].strip()
            at = match.end()
            if entries and not _has_name(name):
                before = entries[-1]
                if before.written or _WORK.search(before.name):
                    # 한 인증의 기간을 이어 적은 경우.
                    name = before.name
                else:
                    # 이름을 윗줄에 쓰고 기간만 다음 줄에 쓴 경우.
                    name = f"{entries.pop().name} {name}"
            entries.append(_read_period(name, match))
        if at == 0:
            is_isms = _is_isms(line) and not _WORK.search(line)
            entries.append(Entry(line, None, None, None, False, is_isms))
    return tuple(entries)


def _read_period(name: str, match: re.Match[str]) -> Entry:
    if _WORK.search(name):
        return Entry(name, None, None, None, False, False)
    start = _day(match[1], match[2], match[3], first=True)
    end = _day(match[4], match[5], match[6], first=False)
    has_days = bool(match[3] and match[6])
    return Entry(name, match[0].strip(), start, end, has_days, _is_isms(name))


def _day(year: str, month: str, day: str | None, *, first: bool) -> date | None:
    full, number = int(year) + (2000 if len(year) == 2 else 0), int(month)
    try:
        if day:
            return date(full, number, int(day))
        return date(full, number, 1 if first else monthrange(full, number)[1])
    except ValueError:
        return None


def _has_name(name: str) -> bool:
    return re.search(r"[A-Za-z가-힣]{2}", _FILLER.sub("", name)) is not None


def _is_isms(name: str) -> bool:
    """이름이 여럿이면 기간에 가장 가까운 것을 따른다."""
    if _NOT_THREE_YEARS.search(name):
        return False
    other = [match.end() for match in _OTHER.finditer(name)]
    isms = [match.end() for match in _ISMS.finditer(name)]
    if isms:
        return max(isms) > max(other, default=-1)
    # "ISO 27001 (국제 정보보호 관리체계)"처럼 다른 인증을 풀어 쓴 말일 수 있다.
    return not other and _ISMS_KOREAN.search(name) is not None
