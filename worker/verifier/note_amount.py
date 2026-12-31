"""본문 금액과 주석 표에 실린 같은 항목의 금액이 일치하는지 본다.

주석 표는 형식이 정해져 있지 않아 이름이 같아도 담은 범위가 다를 수 있다. 그래서 한 기간의
금액이 본문과 맞는 자리만 본문 항목과 이어진 것으로 보고, 같은 자리의 다른 기간 금액을 비교한다.
이을 수 없는 항목은 불일치로 추측하지 않고 "검증 불가"로 남긴다. 판정에는 값의 크기만 쓴다.
주석은 비용이나 차감 항목의 부호를 본문과 다르게 적는 일이 많기 때문이다.
"""

import re
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from worker.parsing.model import Fact, Period, Scope, SourceLocation, XbrlReport
from worker.parsing.notes import (
    FilingNotes,
    NotePeriod,
    NoteRow,
    NoteTable,
    PrintedItem,
    note_title,
    read_caption_period,
    read_period,
)
from worker.verifier.calculation import (
    MISMATCH_VERDICT,
    Amount,
    Unusable,
    amount_of,
    statement_facts,
)
from worker.verifier.finding import Cause, Evidence, Finding, Recalculation, Verdict
from worker.verifier.interval import Interval, total
from worker.verifier.reconciliation_table import is_reconciliation
from worker.verifier.rule import Rule, Standard

DISCONTINUED = "ifrs-full_ProfitLossFromDiscontinuedOperations"

# 재무상태표(2), 손익계산서(3), 포괄손익계산서(4)의 역할 번호. 이름은 옛 공시에서 영어뿐이라 쓰지
# 않는다. 금융업 양식은 `DX220005`, `DS220000`처럼 글자가 하나 더 붙는다.
_STATEMENT = re.compile(r"\[D[A-Z]?[234]\d{5}\]")
_SHORTEST_YEAR = 360

_DECORATION = re.compile(r"\([^)]*\)|\[[^\]]*\]|[\s:ㆍ·,*]|및|(?<=\S)[와과](?=\s)|^[\d.]+")
# 항목 이름 앞의 번호. `Ⅱ.`, `가.`
_NUMBERING = re.compile(r"^(?:(?:[Ⅰ-Ⅻ]+|[IVX]+|[가-하]|\d+)\.)+")
_CURRENTNESS = re.compile(r"^(?:비?유동성?|[장단]기)")
_CURRENT_PART = re.compile(r"비?유동성?")
# 유동과 비유동으로 나눈 행이나 열.
_CURRENT_NAME = re.compile(r"(비?유동)성?(?:항목|부분|분|자산|부채)?")
_NONCURRENT_CONCEPT = re.compile(r"Non[Cc]urrent|Long[Tt]erm")
_CURRENT_CONCEPT = re.compile(r"Current|Short[Tt]erm")
_CURRENT, _NONCURRENT = "유동", "비유동"
_TOTAL_SUFFIX = re.compile(r"(?:합|소|총)?계$")
# 회사마다 다르게 적지만 같은 항목인 이름.
_PRETAX = [
    f"법인세{cost}차감전{net}{sign}"
    for cost in ("비용", "")
    for net in ("순", "")
    for sign in ("이익", "손실", "손익")
]
_WORDINGS = (
    frozenset({"매출액", "매출", "영업수익", "수익"}),
    frozenset({"영업이익", "영업손실", "영업손익"}),
    frozenset({"당기순이익", "당기순손실", "당기순손익"}),
    frozenset({"금융원가", "금융비용"}),
    frozenset({"기타이익", "기타수익", "기타영업외수익"}),
    frozenset({"기타손실", "기타비용", "기타영업외비용"}),
    frozenset(_PRETAX),
)
# 본문 항목과 금액이 같을 때가 많지만 담은 범위가 다를 수 있는 이름. 다르면 "검토 필요"로 둔다.
_RELATED = {
    "ifrs-full_Revenue": frozenset({"고객과의계약에서생기는수익", "고객과의계약에서생기는매출"}),
    "dart_CapitalSurplus": frozenset({"주식발행초과금"}),
    "ifrs-full_IntangibleAssetsOtherThanGoodwill": frozenset({"무형자산"}),
}
_NAMELESS = frozenset({"구분", "과목", "계정과목", "내역"})
# 원가나 충당금이 아니라 재무제표에 실리는 금액을 담은 행과 열의 이름.
_CARRYING = re.compile(
    r"(?:합|총|소)?계|총합계|합계액|총액|순액|금액|잔액|차감(?:후)?(?:계|잔액)"
    r"|순?장부(?:금액|가액)(?:합?계)?|순장부"
)
_BALANCE = re.compile(r"(?P<when>기초|기말)의?순?(?:장부)?(?:금액|가액|잔액)?")
# 제목 바로 뒤에 설명이 붙은 공시가 있다. `재고자산당기말 현재`는 되고 `재고자산평가손실`은 안 된다.
_TITLE_END = r"(?:$|[(\[<\d①]|당|전|보고|연결|회사|의|제)"

# 표 설명에서 항목 이름의 앞과 뒤에 올 수 있는 말. 앞에 다른 말이 붙으면 다른 항목이다.
_SUBJECT_START = (
    r"(?:^|[^가-힣]|[당전]기[말중의]?|현재|중|발생한|인식한|인식된|(?:회사|당사|연결실체)의)"
)
_SUBJECT_END = r"(?:의?(?:상세|세부|구성|주요|변동)*(?:내역|내용|현황)|[^가-힣]*$)"

_NOT_PRINTED = "XBRL 금액이 공시 원본의 재무제표에서 확인되지 않음"
_NO_NAME = "본문의 재무제표에 이 항목의 XBRL 이름이 없어 XBRL 금액이 맞는지 확인하지 못함"

type _Names = tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Position:
    """당기와 전기 표에서 같은 자리임을 알아볼 수 있는 이름. 기간은 뺀다."""

    note: int
    columns: tuple[_Names, ...]
    row: _Names
    column: _Names
    # 금액 없이 이름만 있는 윗줄. 그 아래 첫 합계까지가 그 줄의 세부 내역이다.
    section: str
    # 이름이 같은 행이 표에 여러 번 나올 때의 순서(소계 등). 기초와 기말은 다른 이름으로 센다.
    order: int


@dataclass(frozen=True, slots=True)
class NoteAmount:
    position: _Position
    period: NotePeriod
    value: Decimal
    interval: Interval
    table: NoteTable
    row: NoteRow
    column: int

    @property
    def years_ago(self) -> int:
        """잔액이면 몇 년 전 연말인지. 당기초는 전기말이다."""
        return self.period.years_ago + self.period.opening

    @property
    def place(self) -> str:
        return f"주석 {self.table.number} {' / '.join(self._names)}"

    @property
    def path(self) -> tuple[str, ...]:
        """화면에 보일 자리. 주석의 번호와 제목, 줄과 열의 이름 순서다."""
        title = note_title(self.table.heading)
        number = f"주석 {self.table.number}"
        return (f"{number}. {title}" if title else number, *self._names)

    @property
    def _names(self) -> tuple[str, ...]:
        names = dict.fromkeys((*self.row.labels, *self.table.columns[self.column]))
        return tuple(name for name in names if name)


@dataclass(frozen=True, slots=True)
class StatementItem:
    concept: str
    label: str
    # 유동·비유동 같은 앞말을 뗀 이름도 함께 찾는다.
    names: frozenset[str]
    related: frozenset[str]
    # 유동·비유동 표시가 따로 있는 표에서 쓰는 이름. `기타유동자산`은 `기타자산`이다.
    undivided: frozenset[str]
    currentness: str
    is_balance: bool
    # 몇 년 전 값인지로 찾는다. 당기가 0이다.
    amounts: dict[int, tuple[Period, Amount]]
    # 공시 원본의 재무제표에 적힌 금액의 크기. XBRL과 다르게 적힌 공시가 있다.
    printed: frozenset[Decimal]


def comparable_tables(notes: FilingNotes, rule: Rule, scope: Scope) -> list[NoteTable]:
    """본문 금액의 내역일 수 있는 표. 종전 금액과 새 금액을 함께 적은 조정표는 내역이 아니다."""
    has_reconciliation = rule.standard is Standard.KIFRS_1118
    return [
        table
        for table in notes.tables
        if table.scope is scope and not (has_reconciliation and is_reconciliation(table))
    ]


def verify_note_amounts(
    report: XbrlReport, rule: Rule, notes: FilingNotes | None
) -> tuple[Finding, ...]:
    """재무상태표와 손익계산서의 모든 항목을 주석 표의 금액과 비교한다."""
    findings: list[Finding] = []
    for scope in rule.applies_to.scopes:
        items = statement_items(report, scope, notes.printed if notes else {})
        if not items:
            if reason := no_items_reason(report, scope):
                findings.append(not_verifiable(rule, scope, None, reason))
            continue
        fiscal_end = max(period.end for item in items for period, _ in item.amounts.values())
        if not rule.is_valid_on(fiscal_end):
            findings.append(not_verifiable(rule, scope, None, "규칙의 유효기간 밖"))
            continue
        if notes is None:
            reason = "공시 본문이 없어 주석을 읽지 않음"
            findings.append(not_verifiable(rule, scope, None, reason))
            continue
        if reason := _unreadable_reason(notes, scope):
            findings.append(not_verifiable(rule, scope, None, reason))
            continue
        amounts = [
            amount
            for table in comparable_tables(notes, rule, scope)
            for amount in read_amounts(table, fiscal_end)
        ]
        for item in items:
            findings.extend(_verify_item(rule, scope, notes.file, item, items, amounts))
    return tuple(findings)


def _unreadable_reason(notes: FilingNotes, scope: Scope) -> str:
    if any(table.scope is scope for table in notes.tables):
        return ""
    reasons = dict.fromkeys(p.reason for p in notes.problems if p.scope is scope)
    return f"읽은 주석 표가 없음: {', '.join(reasons) or '금액 표를 찾지 못함'}"


# ── 본문 항목 ─────────────────────────────────────────────


def _statement_concepts(report: XbrlReport, scope: Scope) -> dict[str, None]:
    return dict.fromkeys(
        concept
        for relation in report.relations
        if relation.scope is scope and _STATEMENT.search(relation.role_name)
        for concept in (relation.total, *(item.concept for item in relation.items))
    )


def no_items_reason(report: XbrlReport, scope: Scope) -> str:
    """비교할 항목이 없는 이유. 보고서에 그 범위의 재무제표가 아예 없으면 빈 글자."""
    if not statement_facts(report, scope):
        return ""
    if not _statement_concepts(report, scope):
        return "XBRL에서 재무상태표와 손익계산서를 찾지 못함"
    return "XBRL에 비교할 수 있는 원화 금액이 없음"


def statement_items(
    report: XbrlReport, scope: Scope, printed: Mapping[tuple[Scope, str], PrintedItem]
) -> list[StatementItem]:
    concepts = _statement_concepts(report, scope)
    by_concept: dict[str, dict[Period, list[Fact]]] = defaultdict(dict)
    for (concept, period, unit), facts in statement_facts(report, scope).items():
        if concept in concepts and unit == "KRW":
            by_concept[concept][period] = facts
    if not by_concept:
        return []
    fiscal_end = max(period.end for periods in by_concept.values() for period in periods)
    items: list[StatementItem] = []
    bodies = {
        concept: printed.get((scope, _reported_name(concept, periods)))
        for concept, periods in by_concept.items()
    }
    full_names = {
        concept: _full_names(report.label(concept), bodies[concept]) for concept in by_concept
    }
    for concept, periods in by_concept.items():
        amounts: dict[int, tuple[Period, Amount]] = {}
        for period, facts in periods.items():
            years = _years_ago(period, fiscal_end)
            amount = usable(facts)
            if years is not None and amount is not None:
                amounts[years] = (period, amount)
        if amounts:
            label = report.label(concept)
            full = full_names[concept]
            taken = {name for c, names in full_names.items() if c != concept for name in names}
            body = bodies[concept]
            is_balance = next(iter(amounts.values()))[0].start is None
            items.append(
                StatementItem(
                    concept,
                    label,
                    names=_wordings(full | {_CURRENTNESS.sub("", name) for name in full}, taken),
                    related=_RELATED.get(concept, frozenset()) - taken,
                    undivided=frozenset({_CURRENT_PART.sub("", name) for name in full} - {""}),
                    currentness=_currentness(full, concept),
                    is_balance=is_balance,
                    amounts=amounts,
                    printed=body.amounts if body else frozenset(),
                )
            )
    return items


def _reported_name(concept: str, periods: Mapping[Period, Sequence[Fact]]) -> str:
    """공시 원본의 표에는 표준 이름으로 바꾸기 전의 이름이 적혀 있다."""
    return next((f.location.concept for facts in periods.values() for f in facts), concept)


def _full_names(label: str, body: PrintedItem | None) -> set[str]:
    return {normalize(text) for text in (label, *(body.labels if body else ()))}


def _wordings(names: set[str], taken: set[str]) -> frozenset[str]:
    """다른 본문 항목의 이름이기도 한 표현은 어느 항목인지 알 수 없어 쓰지 않는다."""
    others = {name for same in _WORDINGS if same & names for name in same} - taken
    return frozenset((names | others) - {""})


def _currentness(names: set[str], concept: str) -> str:
    if any(_NONCURRENT in name for name in names) or _NONCURRENT_CONCEPT.search(concept):
        return _NONCURRENT
    if any(_CURRENT in name for name in names) or _CURRENT_CONCEPT.search(concept):
        return _CURRENT
    return ""


def _years_ago(period: Period, fiscal_end: date) -> int | None:
    """회계연도 말의 잔액이나 한 해 전체의 금액만 쓴다."""
    if (period.end.month, period.end.day) != (fiscal_end.month, fiscal_end.day):
        return None
    if period.start is not None and (period.end - period.start).days < _SHORTEST_YEAR:
        return None
    return fiscal_end.year - period.end.year


def usable(facts: Sequence[Fact]) -> Amount | None:
    try:
        return amount_of(facts)
    except Unusable:
        return None


# ── 주석 금액 ─────────────────────────────────────────────


def read_amounts(table: NoteTable, fiscal_end: date) -> Iterator[NoteAmount]:
    captioned = [p for text in table.captions if (p := read_caption_period(text))]
    base = captioned[-1] if captioned else None
    texts = [text for names in table.columns for text in names]
    texts += [text for row in table.rows for text in row.labels]
    explicit = {p.years_ago for text in texts if (p := read_period(text, fiscal_end))}
    if base and len(explicit) == 1 and base.years_ago not in explicit:
        # `(전기)` 표의 머리글에 `당기말`이라고 적은 공시가 있다. 어느 쪽이 맞는지 알 수 없다.
        return
    columns = tuple(_names(column, fiscal_end) for column in table.columns)
    orders: dict[_Names, int] = defaultdict(int)
    section = ""
    for row in table.rows:
        labels = _names(row.labels, fiscal_end)
        if labels and all(c.value is None and c.text in ("", *row.labels) for c in row.cells):
            section = labels[-1]
        orders[row.labels] += 1
        for x, cell in enumerate(row.cells):
            period = _period((*row.labels, *table.columns[x]), base, fiscal_end)
            if cell.value is None or period is None:
                continue
            position = _Position(
                table.number, columns, labels, columns[x], section, orders[row.labels]
            )
            interval = Interval.of(abs(cell.value), table.precision)
            yield NoteAmount(position, period, abs(cell.value), interval, table, row, x)
        if labels and (is_carrying(labels[-1]) or _TOTAL_SUFFIX.search(labels[-1])):
            section = ""


def _names(texts: Sequence[str], fiscal_end: date) -> _Names:
    """기간을 뺀 행이나 열의 이름."""
    names = (normalize(text) for text in texts if read_period(text, fiscal_end) is None)
    return tuple(
        "잔액" if _BALANCE.fullmatch(name) else name
        for name in names
        if name and name not in _NAMELESS
    )


def _period(texts: Sequence[str], base: NotePeriod | None, fiscal_end: date) -> NotePeriod | None:
    explicit = {p for text in texts if (p := read_period(text, fiscal_end))}
    balance = {m["when"] for text in texts if (m := _BALANCE.fullmatch(normalize(text)))}
    if len(explicit) > 1 or len(balance) > 1:
        return None
    period = explicit.pop() if explicit else base
    if period is None or not balance or period.opening:
        return period
    return NotePeriod(period.years_ago, opening="기초" in balance)


def normalize(text: str) -> str:
    return _NUMBERING.sub("", "".join(_DECORATION.sub("", text).split()))


# ── 비교 ──────────────────────────────────────────────────


def _verify_item(
    rule: Rule,
    scope: Scope,
    file: str,
    item: StatementItem,
    items: Sequence[StatementItem],
    amounts: Sequence[NoteAmount],
) -> list[Finding]:
    matched: dict[int, NoteAmount] = {}
    doubtful: list[NoteAmount] = []
    for group in _groups(item, amounts):
        same = [a for a in group if a.value and _agrees(item, a)]
        if not same:
            continue
        for amount in same:
            matched.setdefault(amount.years_ago, amount)
        doubtful.extend(
            a for a in group if not _agrees(item, a) and not _explained(item, items, a, amounts)
        )

    findings = [_finding(rule, scope, file, item, amount) for _, amount in sorted(matched.items())]
    seen: set[tuple[int, Decimal]] = set()
    # 항목의 주석에서 나온 불일치를 먼저 남긴다. 같은 금액이 여러 표에 되풀이되면 한 번만 적는다.
    for amount in sorted(doubtful, key=lambda a: not _is_own(item, a)):
        if (amount.years_ago, amount.value) not in seen:
            seen.add((amount.years_ago, amount.value))
            findings.append(
                _mismatch(
                    rule,
                    scope,
                    file,
                    item,
                    amount,
                    _doubt(item, items, amount, amounts, own=_is_own(item, amount)),
                )
            )
    if not findings:
        findings.append(not_verifiable(rule, scope, item, "같은 금액이 실린 주석 표를 찾지 못함"))
    return findings


def is_linked(item: StatementItem, amounts: Sequence[NoteAmount]) -> bool:
    """이름과 금액으로 이 항목의 주석 표를 하나라도 찾았는지."""
    return any(a.value and _agrees(item, a) for group in _groups(item, amounts) for a in group)


def verify_linked(
    rule: Rule,
    scope: Scope,
    file: str,
    item: StatementItem,
    items: Sequence[StatementItem],
    linked: Iterable[NoteAmount],
    amounts: Sequence[NoteAmount],
) -> tuple[Finding, ...]:
    """모델이 이은 주석 자리의 금액을 비교한다. 이은 것이 틀릴 수 있어 "오류"로 판정하지 않는다."""
    findings = []
    for amount in linked:
        if amount.years_ago not in item.amounts:
            continue
        if _agrees(item, amount):
            finding = _finding(rule, scope, file, item, amount)
        elif _explained(item, items, amount, amounts):
            reason = "다른 항목이나 다른 줄의 금액으로 설명되어 담은 범위가 다를 수 있음"
            finding = _finding(
                rule, scope, file, item, amount, Verdict.REVIEW, reason, Cause.COVERAGE
            )
        else:
            # 본문과 이름이 다른 줄이라, 그 줄의 이름으로 표가 무엇의 내역인지 본다.
            names = frozenset(n for n in amount.position.row if not is_carrying(n))
            own = not names or _is_subject(amount, names)
            doubt = _doubt(item, items, amount, amounts, own=own)
            finding = _mismatch(rule, scope, file, item, amount, doubt)
            if finding.verdict is Verdict.ERROR:
                finding = replace(finding, verdict=Verdict.POSSIBLE)
        findings.append(replace(finding, reason=f"모델이 이은 항목. {finding.reason}"))
    return tuple(findings)


def _groups(item: StatementItem, amounts: Sequence[NoteAmount]) -> list[list[NoteAmount]]:
    """본문 항목을 담을 수 있는 금액을 자리별로 묶는다."""
    by_position: dict[_Position, list[NoteAmount]] = defaultdict(list)
    for amount in amounts:
        if amount.years_ago in item.amounts and _may_show(item, amount):
            by_position[amount.position].append(amount)
    groups: list[list[NoteAmount]] = []
    for found in by_position.values():
        by_table: dict[int, list[NoteAmount]] = defaultdict(list)
        for amount in found:
            by_table[amount.table.line].append(amount)
        single: list[NoteAmount] = []
        for table in by_table.values():
            if len({amount.years_ago for amount in table}) > 1:
                groups.append(table)
            else:
                # 당기와 전기를 표 두 개로 나눈 경우.
                single.extend(table)
        if single:
            groups.append(single)
    return groups


def _may_show(item: StatementItem, amount: NoteAmount) -> bool:
    if amount.period.opening and not item.is_balance:
        return False
    position = amount.position
    if not (position.row or position.column):
        return False
    divided = {
        match[1]
        for name in (*position.row, *position.column, position.section)
        if (match := _CURRENT_NAME.fullmatch(name))
    }
    if divided - {item.currentness}:
        return False
    names = item.names | item.undivided if divided else item.names
    row = [name for name in position.row if not _CURRENT_NAME.fullmatch(name)]
    column = [name for name in position.column if not _CURRENT_NAME.fullmatch(name)]
    if row and _is_name(row[-1], names):
        return all(map(is_carrying, column))
    others = [name for name in (*row, *column) if not is_carrying(name)]
    if len(others) == 1 and _is_name(others[0], names):
        return True
    # 줄이 하나뿐인 표는 그 줄이 곧 합계다.
    is_total = not others or (len(amount.table.rows) == 1 and all(map(is_carrying, column)))
    return is_total and _is_subject(amount, names | item.related)


def _is_name(text: str, names: frozenset[str]) -> bool:
    return text in names or _TOTAL_SUFFIX.sub("", text) in names


def is_total(name: str) -> bool:
    return is_carrying(name) or _TOTAL_SUFFIX.search(name) is not None


def is_carrying(name: str) -> bool:
    return _CARRYING.fullmatch(name) is not None


def _is_subject(amount: NoteAmount, names: frozenset[str]) -> bool:
    """이름 없는 합계가 그 항목의 합계인지 윗줄, 표 설명, 주석 제목으로 본다."""
    section = amount.position.section
    if section and not _CURRENT_NAME.fullmatch(section):
        described = _is_name(section, names)
    else:
        described = _is_described(amount.table.subject, names)
    return described or _is_titled(amount.table.heading, names)


def _is_described(subject: str, names: frozenset[str]) -> bool:
    """`당기와 전기 중 금융비용의 내역은 다음과 같습니다`. 마지막 문장만 본다."""
    sentence = [text for text in re.split(r"다\s?\.", subject) if text.strip()][-1:]
    compact = "".join(map(normalize, sentence))
    return any(re.search(_SUBJECT_START + re.escape(n) + _SUBJECT_END, compact) for n in names)


def _is_own(item: StatementItem, amount: NoteAmount) -> bool:
    """그 항목을 설명하는 주석인지. `금융수익 및 금융비용`은 두 항목의 주석이다."""
    names = item.names | item.undivided
    heading = amount.table.heading
    parts = [heading, *(heading[m.end() :] for m in re.finditer(r"및|[와과]\s|,", heading))]
    return _is_subject(amount, names) or any(_is_titled(part, names) for part in parts)


def _is_titled(heading: str, names: Iterable[str]) -> bool:
    compact = re.sub(r"(?<=\S)[와과](?=\s)|및|\s", "", heading)
    return any(re.match(re.escape(name) + _TITLE_END, compact) for name in names)


def _agrees(item: StatementItem, amount: NoteAmount) -> bool:
    _, reported = item.amounts[amount.years_ago]
    return _is_close(reported, amount.value, amount)


def _is_close(reported: Amount, value: Decimal, amount: NoteAmount) -> bool:
    difference = abs(total((abs(reported.value), -value)))
    return difference <= total((tolerance_of(amount), reported.interval.half_width))


def _is_same_size(other: NoteAmount, value: Decimal, amount: NoteAmount) -> bool:
    return abs(total((other.value, -value))) <= tolerance_of(amount)


def tolerance_of(amount: NoteAmount) -> Decimal:
    """주석의 합계는 반올림한 금액을 더한 값일 수 있어, 표에 실린 줄 수만큼 오차가 쌓인다."""
    lines = max(len(amount.table.rows), len(amount.table.columns)) + 1
    return total([amount.interval.half_width] * lines)


def _explained(
    item: StatementItem,
    items: Sequence[StatementItem],
    amount: NoteAmount,
    amounts: Sequence[NoteAmount],
) -> bool:
    """범위가 다른 금액임을 알 수 있으면 불일치가 아니다."""
    _, reported = item.amounts[amount.years_ago]
    others = [
        other.amounts[amount.years_ago][1]
        for other in items
        if other is not item and amount.years_ago in other.amounts
    ]
    difference = abs(total((abs(reported.value), -amount.value)))
    column = [row.cells[amount.column].value for row in amount.table.rows]
    # 세부 항목마다 표를 따로 둔 주석에서는 다른 표의 같은 기간 금액을 더해야 본문 금액이 된다.
    in_note = [
        a.value
        for a in amounts
        if a.table.number == amount.table.number and a.years_ago == amount.years_ago
    ]
    in_table = [abs(cell.value) for r in amount.table.rows for cell in r.cells if cell.value]
    return (
        # 다른 본문 항목의 금액이거나, 다른 본문 항목을 더하거나 뺀 금액이다.
        any(_is_close(o, amount.value, amount) or _is_close(o, difference, amount) for o in others)
        # 같은 표나 같은 주석의 다른 금액을 더하거나 뺀 금액이다.
        or any(
            v and abs(total((abs(v), -difference))) <= tolerance_of(amount)
            for v in (*column, *in_note)
        )
        # 본문 금액이 같은 표의 다른 줄에 있다.
        or (reported.value != 0 and any(_is_close(reported, value, amount) for value in in_table))
    )


def _doubt(
    item: StatementItem,
    items: Sequence[StatementItem],
    amount: NoteAmount,
    amounts: Sequence[NoteAmount],
    *,
    own: bool,
) -> str:
    """불일치라고 보기 어려운 이유. 없으면 빈 글자."""
    _, reported = item.amounts[amount.years_ago]
    if not item.printed:
        return _NO_NAME
    if abs(reported.value) not in item.printed:
        return _NOT_PRINTED
    if not own:
        return "다른 항목을 설명하는 주석이라 담은 범위가 다를 수 있음"
    if any(a.years_ago == amount.years_ago and _agrees(item, a) for a in amounts):
        return "본문과 같은 금액이 다른 주석 표에 있어, 이 표는 일부만 담았을 수 있음"
    if amount.years_ago > 1:
        return "비교 표시 기간보다 앞선 기간이라 재작성 전 금액일 수 있음"
    difference = abs(total((abs(reported.value), -amount.value)))
    if any(
        a.years_ago == amount.years_ago and _is_same_size(a, difference, amount) for a in amounts
    ):
        return "차이와 같은 금액이 다른 주석에 있어 분류가 다를 수 있음"
    discontinued = next((i for i in items if i.concept == DISCONTINUED), None)
    if (
        not item.is_balance
        and discontinued
        and amount.years_ago in discontinued.amounts
        and discontinued.amounts[amount.years_ago][1].value
    ):
        return "중단영업이 있어 담은 범위가 다를 수 있음"
    return ""


# ── 결과 ──────────────────────────────────────────────────


def _mismatch(
    rule: Rule, scope: Scope, file: str, item: StatementItem, amount: NoteAmount, doubt: str
) -> Finding:
    if doubt:
        verdict, reason = Verdict.REVIEW, f"본문 금액과 다름. {doubt}"
        cause = Cause.XBRL_VALUE if doubt == _NOT_PRINTED else Cause.COVERAGE
    else:
        verdict, cause = MISMATCH_VERDICT[rule.tier], Cause.AMOUNT
        reason = "주석의 같은 자리가 다른 기간에는 본문과 맞는데 이 기간에는 다름"
    return _finding(rule, scope, file, item, amount, verdict, reason, cause)


def _finding(
    rule: Rule,
    scope: Scope,
    file: str,
    item: StatementItem,
    amount: NoteAmount,
    verdict: Verdict = Verdict.CONSISTENT,
    reason: str = "본문 금액과 주석 금액이 허용 오차 안에서 맞음",
    cause: Cause | None = None,
) -> Finding:
    period, reported = item.amounts[amount.years_ago]
    return Finding(
        rule_id=rule.id,
        rule_version=rule.version,
        verdict=verdict,
        statement=f"본문과 주석 - {scope}",
        scope=scope,
        period=period,
        total_concept=item.concept,
        total_label=item.label,
        reason=reason,
        recalculation=Recalculation(
            reported=reported.value,
            computed=amount.value,
            difference=total((abs(reported.value), -amount.value)),
            tolerance=total((tolerance_of(amount), reported.interval.half_width)),
            expression=f"{amount.place} = {amount.value:,f}",
        ),
        evidence=(
            Evidence(item.concept, item.label, Decimal(1), reported.value, reported.fact.location),
            Evidence(
                item.concept,
                amount.place,
                Decimal(1),
                amount.value,
                SourceLocation(file, amount.row.line, ""),
                printed=amount.row.cells[amount.column].value,
            ),
        ),
        cause=cause,
    )


def not_verifiable(rule: Rule, scope: Scope, item: StatementItem | None, reason: str) -> Finding:
    return Finding(
        rule_id=rule.id,
        rule_version=rule.version,
        verdict=Verdict.NOT_VERIFIABLE,
        statement=f"본문과 주석 - {scope}",
        scope=scope,
        period=None,
        total_concept=item.concept if item else "",
        total_label=item.label if item else "전체 항목",
        reason=reason,
    )
