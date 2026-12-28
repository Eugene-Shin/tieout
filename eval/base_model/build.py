"""실제 공시에서 비교 문항 50개를 만든다.

    uv run --with openpyxl python -m eval.base_model.build           # questions.jsonl을 다시 쓴다
    uv run python -m eval.base_model.build --fetch                   # OpenDART 원본을 받는다
    uv run --with openpyxl python -m eval.base_model.build --check   # 저장된 문항과 같은지만 본다

원본은 data/ 에 있어야 한다(docs/model-comparison.md의 "다시 만들기"). 오류를 심는 문항은
규칙 엔진으로 다시 계산해, 원래 값으로 되돌리는 설명이 하나뿐인 경우만 쓴다.
"""

import argparse
import json
import os
import random
import sys
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any

from eval.base_model.questions import (
    QUESTIONS_FILE,
    Answer,
    Cause,
    CauseAnswer,
    Kind,
    Question,
    RowsAnswer,
    VerdictAnswer,
    load_questions,
)
from worker.collectors.opendart import OpenDartClient, ReportCode
from worker.parsing.model import CalculationRelation, Fact, Scope, XbrlReport
from worker.parsing.xbrl import load_report
from worker.verifier.calculation import SCOPE_AXIS, SCOPE_MEMBERS, verify_calculations
from worker.verifier.finding import Finding, Verdict
from worker.verifier.rule import load_rules

ROOT = Path(__file__).resolve().parents[2]
DART = ROOT / "data" / "raw" / "opendart"
KISA_FILE = ROOT / "data" / "raw" / "kisa" / "kisa-2016-2026.xlsx"

YEAR, PRIOR_YEAR = 2025, 2024
THOUSAND = Decimal(1000)

# 회사 이름: (고유번호, 2025 사업보고서 접수번호)
FILINGS = {
    "삼성전자": ("00126380", "20260310002820"),
    "안랩": ("00298270", "20260320000868"),
    "오뚜기": ("00141529", "20260318000621"),
    "농심": ("00108241", "20260311003892"),
    "유한양행": ("00145109", "20260312001236"),
    "셀트리온": ("00413046", "20260316001415"),
    "롯데쇼핑": ("00120526", "20260312001405"),
    "LG유플러스": ("00231363", "20260313000442"),
    "NAVER": ("00266961", "20260313001021"),
    "SK텔레콤": ("00159023", "20260318000532"),
}
XBRL_COMPANIES = ("삼성전자", "안랩", "오뚜기", "농심", "유한양행")
REPORT_COMPANIES = {
    "empSttus": ("삼성전자", "셀트리온", "롯데쇼핑"),
    "exctvSttus": ("LG유플러스", "셀트리온", "NAVER", "SK텔레콤"),
}


class BuildError(Exception):
    """문항의 전제가 원문과 맞지 않는다."""


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fetch", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    if args.fetch:
        fetch()
        return 0
    questions = build()
    if args.check:
        same = questions == load_questions()
        print("저장된 문항과 같다" if same else "저장된 문항과 다르다")
        return 0 if same else 1
    text = "".join(f"{question.model_dump_json()}\n" for question in questions)
    QUESTIONS_FILE.write_text(text, encoding="utf-8")
    print(f"문항 {len(questions)}개를 {QUESTIONS_FILE.relative_to(ROOT)}에 썼다")
    return 0


def fetch() -> None:
    """문항에 쓰는 원본만 받는다. 이미 있으면 다시 받지 않는다."""
    with OpenDartClient(os.environ.get("OPENDART_API_KEY", ""), DART) as client:
        for company in XBRL_COMPANIES:
            client.xbrl(FILINGS[company][1], ReportCode.ANNUAL)
        for endpoint, companies in REPORT_COMPANIES.items():
            for company in companies:
                client.report_rows(endpoint, FILINGS[company][0], YEAR, ReportCode.ANNUAL)


def build() -> tuple[Question, ...]:
    questions = (*_mapping(), *_causes(), *_verdicts())
    if len(questions) != 50 or len({question.id for question in questions}) != 50:
        raise BuildError(f"문항이 50개가 아니다: {len(questions)}개")
    return questions


# ── 원문 ──────────────────────────────────────────────────────


@cache
def _report(company: str) -> XbrlReport:
    return load_report(DART / "xbrl" / f"{FILINGS[company][1]}_11011.zip")


def _rows(company: str, endpoint: str) -> list[dict[str, str]]:
    path = DART / "report" / f"{endpoint}_{FILINGS[company][0]}_{YEAR}_11011.json"
    rows: list[dict[str, str]] = json.loads(path.read_bytes())["list"]
    return rows


@cache
def _kisa_rows() -> list[tuple[Any, ...]]:
    # openpyxl은 문항을 다시 만들 때만 쓰므로 프로젝트 의존성에 넣지 않는다.
    import openpyxl  # type: ignore[import-untyped]

    book = openpyxl.load_workbook(KISA_FILE, read_only=True)
    return list(book.active.iter_rows(values_only=True))


def _kisa(name: str) -> tuple[int, dict[str, Any]]:
    """2026년 공시의 (Excel 행 번호, 항목)."""
    header, *rows = _kisa_rows()
    found = [
        (number, dict(zip(header, row, strict=True)))
        for number, row in enumerate(rows, start=2)
        if row[0] == 2026 and row[1] == name
    ]
    if len(found) != 1:
        raise BuildError(f"KISA 2026년 공시에서 {name}을 하나로 정할 수 없다")
    return found[0]


def _dart_source(company: str) -> dict[str, Any]:
    number = FILINGS[company][1]
    return {
        "document": f"{company} {YEAR} 사업보고서",
        "rcept_no": number,
        "url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={number}",
    }


def _kisa_source(name: str, excel_row: int) -> dict[str, Any]:
    return {
        "document": "KISA 정보보호 공시 종합포털 공시통계 Excel (2016~2026)",
        "url": "https://isds.kisa.or.kr/kr/member/publish/corp/statistice.do?menuNo=204944",
        "company": name,
        "excel_row": excel_row,
    }


def _facts(company: str, scope: Scope, concept: str, year: int) -> list[Fact]:
    """재무제표 본문 값. 기간 항목은 1년치만 본다."""
    dimensions = frozenset({(SCOPE_AXIS, SCOPE_MEMBERS[scope])})
    return [
        fact
        for fact in _report(company).facts
        if fact.concept == concept
        and fact.context.dimensions == dimensions
        and fact.value is not None
        and fact.context.period.end.isoformat() == f"{year}-12-31"
        and (
            fact.context.period.start is None
            or fact.context.period.start.isoformat() == f"{year}-01-01"
        )
    ]


def _fact(company: str, scope: Scope, concept: str, year: int = YEAR) -> Fact:
    facts = _facts(company, scope, concept, year)
    if not facts:
        raise BuildError(f"{company} {scope} {year}: {concept}이 없다")
    return facts[0]


def _where(fact: Fact) -> dict[str, Any]:
    return {
        "concept": fact.concept,
        "value": str(fact.value),
        "file": fact.location.file,
        "line": fact.location.line,
        "context": fact.location.context_id,
    }


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    lines = [header, ["---"] * len(header), *rows]
    return "\n".join(f"| {' | '.join(line)} |" for line in lines)


def _won(value: Decimal | None) -> str:
    return "-" if value is None else f"{value:,f}".removesuffix(".0")


# ── 역할 1: 항목 매핑 ─────────────────────────────────────────

CON, SEP = Scope.CONSOLIDATED, Scope.SEPARATE
CASH = "ifrs-full_CashAndCashEquivalents"
CASH_BEGIN = "dart_CashAndCashEquivalentsAtBeginningOfPeriodCf"
CASH_END = "dart_CashAndCashEquivalentsAtEndOfPeriodCf"
CASH_CHANGE = "ifrs-full_IncreaseDecreaseInCashAndCashEquivalents"
CASH_FX = "ifrs-full_EffectOfExchangeRateChangesOnCashAndCashEquivalents"
REVENUE, COST = "ifrs-full_Revenue", "ifrs-full_CostOfSales"
GROSS = "ifrs-full_GrossProfit"
OPERATING = "dart_OperatingIncomeLoss"
PROFIT = "ifrs-full_ProfitLoss"
PROFIT_OWNERS = "ifrs-full_ProfitLossAttributableToOwnersOfParent"
PROFIT_OTHERS = "ifrs-full_ProfitLossAttributableToNoncontrollingInterests"
COMPREHENSIVE = "ifrs-full_ComprehensiveIncome"
ASSETS, CURRENT, NONCURRENT = (
    "ifrs-full_Assets",
    "ifrs-full_CurrentAssets",
    "ifrs-full_NoncurrentAssets",
)
INVENTORY = "ifrs-full_Inventories"
RETAINED = "ifrs-full_RetainedEarnings"
EQUITY = "ifrs-full_Equity"

type Pick = tuple[str, Scope, int]


@dataclass(frozen=True)
class XbrlMapping:
    company: str
    need: str
    answer: tuple[Pick, ...]
    concepts: tuple[str, ...]
    scopes: tuple[Scope, ...] = (CON, SEP)
    # 후보에서 뺄 항목. 필요한 항목이 없는 경우를 만들 때 쓴다.
    hidden: tuple[Pick, ...] = ()


XBRL_MAPPINGS = (
    XbrlMapping(
        "삼성전자",
        "규칙: 현금흐름표의 기말 현금은 재무상태표의 현금및현금성자산과 같아야 한다. "
        "연결, 2025 회계연도를 검증한다.",
        ((CASH_END, CON, YEAR), (CASH, CON, YEAR)),
        (CASH, CASH_BEGIN, CASH_END, CASH_CHANGE, CASH_FX),
    ),
    XbrlMapping(
        "안랩",
        "규칙: 현금흐름표의 당기 기초 현금은 같은 표의 전기 기말 현금과 같아야 한다. "
        "별도, 2025 회계연도를 당기로 검증한다. 현금흐름표의 항목만 고른다. "
        "기간은 원문에 적힌 그대로이고, 원문은 기초 현금에도 그 회계연도의 말일을 붙인다.",
        ((CASH_BEGIN, SEP, YEAR), (CASH_END, SEP, PRIOR_YEAR)),
        (CASH, CASH_BEGIN, CASH_END, CASH_FX),
    ),
    XbrlMapping(
        "오뚜기",
        "벌어들인 이익 가운데 배당 등으로 쓰지 않고 회사에 쌓아 둔 누적 금액. "
        "연결, 2024 회계연도 말 잔액.",
        ((RETAINED, CON, PRIOR_YEAR),),
        (RETAINED, EQUITY, PROFIT, "ifrs-full_EquityAttributableToOwnersOfParent"),
    ),
    XbrlMapping(
        "농심",
        "규칙: 매출 차감 항목(에누리 등)을 빼기 전 매출에서 그 차감 항목을 빼면 "
        "손익계산서의 매출과 같아야 한다. 연결, 2025 회계연도에 쓰는 항목 3개.",
        (
            ("entity00108241_GrossRevenueOfIncomeStatementAbstract", CON, YEAR),
            ("entity00108241_SalesReturnsAndAllowanceOfIncomeStatementAbstract", CON, YEAR),
            (REVENUE, CON, YEAR),
        ),
        (
            "entity00108241_GrossRevenueOfIncomeStatementAbstract",
            "entity00108241_SalesReturnsAndAllowanceOfIncomeStatementAbstract",
            REVENUE,
            COST,
            GROSS,
        ),
    ),
    XbrlMapping(
        "유한양행",
        "규칙: 매출총이익은 매출액에서 매출원가를 뺀 값과 같아야 한다. "
        "별도, 2025 회계연도에 쓰는 항목 3개.",
        ((GROSS, SEP, YEAR), (REVENUE, SEP, YEAR), (COST, SEP, YEAR)),
        (GROSS, REVENUE, COST, OPERATING, INVENTORY),
    ),
    XbrlMapping(
        "삼성전자",
        "규칙: 당기순이익은 지배기업 소유주 몫과 비지배지분 몫의 합과 같아야 한다. "
        "연결, 2025 회계연도에 쓰는 항목 3개.",
        ((PROFIT, CON, YEAR), (PROFIT_OWNERS, CON, YEAR), (PROFIT_OTHERS, CON, YEAR)),
        (PROFIT, PROFIT_OWNERS, PROFIT_OTHERS, COMPREHENSIVE, "ifrs-full_ProfitLossBeforeTax"),
    ),
    XbrlMapping(
        "안랩",
        "규칙: 자산총계는 유동자산과 비유동자산의 합과 같아야 한다. "
        "연결, 2024 회계연도 말에 쓰는 항목 3개.",
        ((ASSETS, CON, PRIOR_YEAR), (CURRENT, CON, PRIOR_YEAR), (NONCURRENT, CON, PRIOR_YEAR)),
        (ASSETS, CURRENT, NONCURRENT, "ifrs-full_EquityAndLiabilities"),
    ),
    XbrlMapping(
        "오뚜기",
        "앞으로 보통주로 바뀔 수 있는 증권이 모두 보통주가 됐다고 보고 계산한 1주당 이익. "
        "별도, 2025 회계연도.",
        (("ifrs-full_DilutedEarningsLossPerShare", SEP, YEAR),),
        (
            "ifrs-full_DilutedEarningsLossPerShare",
            "ifrs-full_BasicEarningsLossPerShare",
            PROFIT,
        ),
    ),
    XbrlMapping(
        "농심",
        "2025 회계연도에 법인세로 실제 낸 현금(돌려받은 금액을 뺀 순액). 연결.",
        (("ifrs-full_IncomeTaxesPaidRefundClassifiedAsOperatingActivities", CON, YEAR),),
        (
            "ifrs-full_IncomeTaxesPaidRefundClassifiedAsOperatingActivities",
            "ifrs-full_IncomeTaxExpenseContinuingOperations",
            "ifrs-full_CurrentTaxLiabilities",
            "ifrs-full_DeferredTaxLiabilities",
            "ifrs-full_InterestPaidClassifiedAsOperatingActivities",
        ),
        scopes=(CON,),
    ),
    XbrlMapping(
        "유한양행",
        "재무상태표의 재고자산. 별도, 2025 회계연도 말 잔액.",
        (),
        (INVENTORY, COST, "ifrs-full_AdjustmentsForDecreaseIncreaseInInventories"),
        hidden=((INVENTORY, SEP, YEAR),),
    ),
)

MAPPING_TASK = (
    "아래 요구에 필요한 행을 후보에서 모두 고른다. 후보에 없는 항목이 필요하면 "
    "비슷한 행으로 대신하지 말고 빈 목록을 낸다.\n\n요구: {need}\n\n후보:\n{table}\n\n"
    '출력 형식: {{"rows": ["R01"]}} (순서는 상관없고, 맞는 행이 없으면 빈 목록)'
)


def _mapping() -> Iterator[Question]:
    for index, spec in enumerate(XBRL_MAPPINGS, start=1):
        yield _xbrl_mapping(f"M{index:02d}", spec)
    yield _employees(
        "M11",
        "삼성전자",
        ({"성별합계"}, {"DX", "DS"}),
        "부문별 행의 합과 성별합계 행은 같은 인원이라 성별마다 어느 쪽을 써도 된다.",
    )
    yield _employees(
        "M12", "셀트리온", ({"관리사무직", "연구개발직", "생산직"},), "합계 행이 따로 없다."
    )
    yield _employees("M13", "롯데쇼핑", ({"백화점", "할인점", "기타"},), "합계 행이 따로 없다.")
    yield _ciso("M14", "LG유플러스", "LG유플러스", "정보보안센터장", _keep_tech_leads)
    yield _ciso("M15", "셀트리온", "(주)셀트리온", "정보보안담당장", _keep_section_heads)
    yield _ciso("M16", "NAVER", "네이버 주식회사", None, lambda _: True)
    yield _ciso("M17", "SK텔레콤", "에스케이텔레콤(주)", None, lambda _: True)
    yield from _kisa_columns()


def _xbrl_mapping(question_id: str, spec: XbrlMapping) -> Question:
    picks: list[Pick] = []
    for concept in spec.concepts:
        for scope in spec.scopes:
            for year in (YEAR, PRIOR_YEAR):
                pick = (concept, scope, year)
                if pick not in spec.hidden and _facts(spec.company, scope, concept, year):
                    picks.append(pick)
    if missing := set(spec.answer) - set(picks):
        raise BuildError(f"{question_id}: 정답 항목이 원문에 없다 {missing}")
    _shuffle(question_id, picks)
    ids = {pick: f"R{number:02d}" for number, pick in enumerate(picks, start=1)}
    report = _report(spec.company)
    table = _table(
        ("행", "항목", "연결·별도", "기간"),
        [
            (
                ids[(concept, scope, year)],
                report.label(concept),
                scope,
                str(_fact(spec.company, scope, concept, year).context.period),
            )
            for concept, scope, year in picks
        ],
    )
    source = _dart_source(spec.company)
    source["facts"] = {
        ids[pick]: _where(_fact(spec.company, pick[1], pick[0], pick[2])) for pick in spec.answer
    }
    if spec.hidden:
        source["note"] = "원문에는 있는 항목을 후보에서 일부러 뺐다"
    return Question(
        id=question_id,
        kind=Kind.MAPPING,
        company=spec.company,
        prompt=MAPPING_TASK.format(need=spec.need, table=table),
        row_ids=tuple(ids.values()),
        accept=(RowsAnswer(rows=tuple(sorted(ids[pick] for pick in spec.answer))),),
        source=source,
    )


def _employees(
    question_id: str, company: str, segment_sets: tuple[set[str], ...], note: str
) -> Question:
    rows = _rows(company, "empSttus")
    ids = [f"R{number:02d}" for number in range(1, len(rows) + 1)]
    table = _table(
        ("행", "사업부문", "성별", "기간의 정함이 없는 근로자", "기간제 근로자", "합계"),
        [
            (i, r["fo_bbm"], r["sexdstn"], r["rgllbr_co"], r["cnttk_co"], r["sm"])
            for i, r in zip(ids, rows, strict=True)
        ],
    )
    need = (
        "정보보호 공시의 총임직원 수와 견줄 회사 전체 직원 수를 만든다. "
        "사업보고서 직원 현황에서 합계 열을 더할 행을 고른다. 같은 사람을 두 번 세면 안 된다."
    )
    numbered = list(zip(ids, rows, strict=True))
    if not {name for names in segment_sets for name in names} <= {r["fo_bbm"] for r in rows}:
        raise BuildError(f"{question_id}: 정답 부문이 원문에 없다")

    def pick(sex: str, segments: set[str]) -> tuple[str, ...]:
        return tuple(i for i, r in numbered if r["sexdstn"] == sex and r["fo_bbm"] in segments)

    answers = tuple(
        RowsAnswer(rows=tuple(sorted(pick("남", men) + pick("여", women))))
        for men in segment_sets
        for women in segment_sets
    )
    source = _dart_source(company) | {"api": "empSttus.json (직원 현황)", "note": note}
    return Question(
        id=question_id,
        kind=Kind.MAPPING,
        company=company,
        prompt=MAPPING_TASK.format(need=need, table=table),
        row_ids=tuple(ids),
        accept=answers,
        source=source,
    )


def _keep_tech_leads(job: str) -> bool:
    return job in {
        "정보보안센터장",
        "CTO",
        "CSO",
        "CHO",
        "품질혁신센터장",
        "CX센터장",
        "커뮤니케이션센터장",
        "클라우드기술Lab장",
        "NW기술그룹장",
        "IT/플랫폼빌드그룹장",
        "정도경영담당",
        "법무실장",
    }


def _keep_section_heads(job: str) -> bool:
    return job.endswith("담당장") and "(겸)" not in job


def _ciso(
    question_id: str, company: str, kisa_name: str, job: str | None, keep: Callable[[str], bool]
) -> Question:
    """정보보호 공시의 CISO와 사업보고서 임원 현황을 잇는다. 이름은 문항에 넣지 않는다."""
    excel_row, disclosure = _kisa(kisa_name)
    title = disclosure["인력현황_CISO_직책명"]
    if disclosure["인력현황_CISO_임원여부"] != "O":
        raise BuildError(f"{question_id}: CISO가 임원이 아니라고 공시됐다")
    rows = [
        (r["ofcps"], r["rgist_exctv_at"], " ".join(r["chrg_job"].split()))
        for r in _rows(company, "exctvSttus")
    ]
    rows = [row for row in rows if keep(row[2])]
    _shuffle(question_id, rows)
    ids = [f"R{number:02d}" for number in range(1, len(rows) + 1)]
    answer = tuple(i for i, row in zip(ids, rows, strict=True) if job and row[2] == job)
    if bool(job) != (len(answer) == 1):
        raise BuildError(f"{question_id}: 정답 임원이 하나가 아니다")
    need = (
        f"정보보호 공시에 CISO(정보보호최고책임자)의 직책명은 '{title}', 임원 여부는 'O'로 "
        "적혀 있다. 사업보고서 임원 현황에서 이 CISO로 확정할 수 있는 행을 고른다. "
        "'센터장'이나 '리더'처럼 정보보호 담당인지 알 수 없는 직책이 같은 것만으로는 "
        "확정하지 않는다."
    )
    table = _table(
        ("행", "직위", "등기 여부", "담당 업무"), [(i, *r) for i, r in zip(ids, rows, strict=True)]
    )
    return Question(
        id=question_id,
        kind=Kind.MAPPING,
        company=company,
        prompt=MAPPING_TASK.format(need=need, table=table),
        row_ids=tuple(ids),
        accept=(RowsAnswer(rows=answer),),
        source={
            "business_report": _dart_source(company) | {"api": "exctvSttus.json (임원 현황)"},
            "security_disclosure": _kisa_source(kisa_name, excel_row),
            "answer_job": job,
        },
    )


KISA_COLUMN_NEEDS = (
    (
        "정보보호 투자 비율을 다시 계산할 때 분자와 분모로 쓰는 열 2개.",
        {"투자현황_정보보호부문 투자액(B)", "투자현황_정보기술부문 투자액(A)"},
    ),
    (
        "정보보호부문 전담인력의 비율을 다시 계산할 때 분자와 분모로 쓰는 열 2개.",
        {"인력현황_정보보호부문 인력(D)", "인력현황_정보기술부문 인력(C)"},
    ),
    (
        "정보보호부문 인력 합계가 내부와 외부 인력의 합과 같은지 볼 때 쓰는 열 3개.",
        {
            "인력현황_정보보호부문 인력(D)",
            "인력현황_정보보호부문 내부인력",
            "인력현황_정보보호부문 외부인력",
        },
    ),
)


def _kisa_columns() -> Iterator[Question]:
    header = [name for name in _kisa_rows()[0] if name and name.startswith(("투자", "인력"))]
    for index, (need, answer) in enumerate(KISA_COLUMN_NEEDS, start=18):
        question_id = f"M{index}"
        columns = list(header)
        _shuffle(question_id, columns)
        ids = {name: f"R{number:02d}" for number, name in enumerate(columns, start=1)}
        # 괄호의 A~D 기호가 답을 알려 주지 않도록 지운다.
        shown = {name: name.split("(")[0].replace("_", " ") for name in columns}
        shown |= {n: f"{shown[n]} (공시된 비율)" for n in columns if "비율" in n}
        table = _table(("행", "정보보호 공시의 열"), [(ids[n], shown[n]) for n in columns])
        yield Question(
            id=question_id,
            kind=Kind.MAPPING,
            company="공통",
            prompt=MAPPING_TASK.format(need=need, table=table),
            row_ids=tuple(ids.values()),
            accept=(RowsAnswer(rows=tuple(sorted(ids[name] for name in answer))),),
            source=_kisa_source("공통 (열 이름)", 1) | {"answer_columns": sorted(answer)},
        )


def _shuffle(question_id: str, items: list[Any]) -> None:
    # 보안용 난수가 아니다. 문항마다 순서를 고정해 다시 만들어도 같게 한다.
    random.Random(question_id).shuffle(items)  # noqa: S311


# ── 역할 2: 불일치 원인 ───────────────────────────────────────


@dataclass(frozen=True)
class Line:
    """검증 표의 한 줄. 첫 줄이 합계다."""

    concept: str
    label: str
    weight: Decimal
    fact: Fact
    shown: Decimal
    prior: Decimal | None
    other_scope: Decimal | None


@dataclass(frozen=True)
class Sheet:
    company: str
    scope: Scope
    relation: CalculationRelation
    lines: tuple[Line, ...]

    def with_value(self, index: int, value: Decimal) -> "Sheet":
        lines = list(self.lines)
        lines[index] = replace(lines[index], shown=value)
        return replace(self, lines=tuple(lines))

    def without(self, *indexes: int) -> "Sheet":
        lines = tuple(line for i, line in enumerate(self.lines) if i not in indexes)
        return replace(self, lines=lines)

    def finding(self) -> Finding:
        """표에 보이는 값으로 규칙 엔진을 돌린다."""
        report = replace(
            _report(self.company),
            facts=tuple(replace(line.fact, value=line.shown) for line in self.lines),
            relations=(self.relation,),
        )
        (rule,) = [r for r in load_rules(ROOT) if r.id == "xbrl-calculation-linkbase"]
        (finding,) = verify_calculations(report, rule)
        return finding


def _sheet(company: str, scope: Scope, total: str) -> Sheet:
    relation = next(r for r in _report(company).relations if r.scope is scope and r.total == total)
    other = SEP if scope is CON else CON
    weights = {total: Decimal(1)} | {item.concept: item.weight for item in relation.items}

    def value(where: Scope, concept: str, year: int) -> Decimal | None:
        facts = _facts(company, where, concept, year)
        return facts[0].value if facts else None

    lines = []
    for concept, weight in weights.items():
        fact = _fact(company, scope, concept)
        if fact.value is None:
            raise BuildError(f"{company} {concept}: 값이 없다")
        prior = value(scope, concept, PRIOR_YEAR)
        separate = value(other, concept, YEAR)
        label = _report(company).label(concept)
        lines.append(Line(concept, label, weight, fact, fact.value, prior, separate))
    return Sheet(company, scope, relation, tuple(lines))


def _swaps(value: Decimal) -> set[Decimal]:
    """이웃한 두 자리를 바꾼 값. 첫 자리가 0이 되는 경우는 뺀다."""
    sign, digits = (-1 if value < 0 else 1), f"{abs(value):f}".split(".")[0]
    results = set()
    for i in range(len(digits) - 1):
        swapped = digits[:i] + digits[i + 1] + digits[i] + digits[i + 2 :]
        if swapped != digits and swapped[0] != "0":
            results.add(sign * Decimal(swapped))
    return results


def _explanations(sheet: Sheet) -> set[tuple[Cause, int]]:
    """표만 보고 세울 수 있는 설명을 모두 찾는다. 하나뿐이어야 문항으로 쓴다."""

    def fixes(index: int, value: Decimal) -> bool:
        return sheet.with_value(index, value).finding().verdict is Verdict.CONSISTENT

    found: set[tuple[Cause, int]] = set()
    for index, line in enumerate(sheet.lines):
        units = (line.shown * THOUSAND, line.shown / THOUSAND)
        if any(fixes(index, value) for value in units):
            found.add((Cause.UNIT, index))
        if any(fixes(index, value) for value in _swaps(line.shown)):
            found.add((Cause.TRANSPOSED, index))
        if fixes(index, -line.shown):
            found.add((Cause.SIGN, index))
        if line.shown != 0 and line.shown == line.prior:
            found.add((Cause.PRIOR, index))
        if line.shown != 0 and line.shown == line.other_scope:
            found.add((Cause.SCOPE, index))
    return found


def _injections(line: Line, cause: Cause) -> Iterator[Decimal]:
    match cause:
        case Cause.UNIT:
            yield line.shown / THOUSAND
            yield line.shown * THOUSAND
        case Cause.PRIOR if line.prior is not None:
            yield line.prior
        case Cause.SCOPE if line.other_scope is not None:
            yield line.other_scope
        case Cause.SIGN:
            yield -line.shown
        case Cause.TRANSPOSED:
            yield from sorted(_swaps(line.shown))


def _inject(sheet: Sheet, cause: Cause, in_total: bool) -> tuple[Sheet, int]:
    """큰 금액부터 시도해, 불일치가 나고 설명이 하나뿐인 첫 경우를 고른다."""
    indexes = [0] if in_total else list(range(1, len(sheet.lines)))
    for index in sorted(indexes, key=lambda i: -abs(sheet.lines[i].shown)):
        for value in _injections(sheet.lines[index], cause):
            if value != value.to_integral_value() or value in (0, sheet.lines[index].shown):
                continue
            broken = sheet.with_value(index, value)
            if broken.finding().verdict is Verdict.CONSISTENT:
                continue
            if _explanations(broken) == {(cause, index)}:
                return broken, index
    raise BuildError(f"{sheet.company} {sheet.relation.total}: '{cause}' 오류를 심을 곳이 없다")


OCI_RECLASSIFIED = "ifrs-full_OtherComprehensiveIncomeThatWillBeReclassifiedToProfitOrLossNetOfTax"
OPERATING_CASH = "ifrs-full_CashFlowsFromUsedInOperatingActivities"
CURRENT_LIABILITIES = "ifrs-full_CurrentLiabilities"
NONCURRENT_LIABILITIES = "ifrs-full_NoncurrentLiabilities"

# (회사, 연결·별도, 합계 항목, 심을 오류, 합계에 심는가)
CAUSES = (
    ("삼성전자", CON, CURRENT, Cause.UNIT, False),
    ("안랩", SEP, NONCURRENT, Cause.UNIT, False),
    ("오뚜기", CON, NONCURRENT_LIABILITIES, Cause.UNIT, True),
    ("오뚜기", CON, CURRENT_LIABILITIES, Cause.PRIOR, False),
    ("유한양행", SEP, CURRENT, Cause.PRIOR, False),
    ("삼성전자", SEP, ASSETS, Cause.PRIOR, True),
    ("농심", CON, NONCURRENT_LIABILITIES, Cause.TRANSPOSED, False),
    ("안랩", CON, CURRENT_LIABILITIES, Cause.TRANSPOSED, False),
    ("유한양행", CON, NONCURRENT, Cause.TRANSPOSED, False),
    ("유한양행", CON, OPERATING_CASH, Cause.SIGN, False),
    ("삼성전자", CON, OCI_RECLASSIFIED, Cause.SIGN, False),
    ("오뚜기", CON, "ifrs-full_ProfitLossBeforeTax", Cause.SCOPE, False),
    ("안랩", CON, CURRENT, Cause.SCOPE, False),
    ("오뚜기", CON, CURRENT, Cause.NONE, False),
    ("삼성전자", CON, CURRENT_LIABILITIES, Cause.NONE, True),
)

CAUSE_TASK = """아래 표는 {company}의 {scope} 재무제표 합계 하나를 검증한 것이다. 첫 행이 합계이고 \
나머지가 세부 항목이다. 금액은 원 단위다. 계산은 코드가 이미 했으니 다시 하지 않아도 된다.
표의 당기 값 가운데 잘못 적힌 행이 많아야 하나 있다. 원인과 그 행을 고른다.

원인:
- 단위 착오: 금액이 1,000배 크거나 작게 적혔다.
- 전기 수치 복사: 당기 칸에 전기 값이 적혔다.
- 자릿수 전치: 이웃한 두 숫자의 자리가 바뀌었다.
- 부호 오류: 양수와 음수가 뒤바뀌었다.
- 연결·별도 혼용: {scope} 칸에 {other} 값이 적혔다.
- 오류 없음: 차이가 허용 오차 안에 있다.

{table}

보고된 합계: {reported}
다시 계산한 합계: {computed}
차이(보고 - 재계산): {difference}
허용 오차: ±{tolerance}

출력 형식: {{"cause": "<원인>", "row": "<행 번호>", "explanation": "<근거 한 문장>"}} \
(오류 없음이면 row는 null)"""


def _causes() -> Iterator[Question]:
    for number, (company, scope, total, cause, in_total) in enumerate(CAUSES, start=1):
        original = _sheet(company, scope, total)
        source = _dart_source(company) | {
            "relation": total,
            "facts": {f"R{i:02d}": _where(x.fact) for i, x in enumerate(original.lines, start=1)},
        }
        row = None
        if cause is not Cause.NONE:
            sheet, index = _inject(original, cause, in_total)
            row = f"R{index + 1:02d}"
        elif in_total:
            sheet = _round_total(original)
            source["note"] = "합계를 1백만원 올려 반올림 차이를 만들었다"
        else:
            sheet = original
        if row or sheet is not original:
            source["changed"] = _changes(original, sheet)
        finding = sheet.finding()
        if (finding.verdict is Verdict.CONSISTENT) is not (cause is Cause.NONE):
            raise BuildError(f"C{number:02d}: 규칙 엔진의 판정이 의도와 다르다")
        yield Question(
            id=f"C{number:02d}",
            kind=Kind.CAUSE,
            company=company,
            prompt=CAUSE_TASK.format(
                company=company,
                scope=scope,
                other=SEP if scope is CON else CON,
                table=_sheet_table(sheet, with_context=True),
                **_numbers(finding),
            ),
            row_ids=tuple(f"R{i:02d}" for i in range(1, len(sheet.lines) + 1)),
            accept=(CauseAnswer(cause=cause, row=row),),
            source=source,
        )


def _round_total(sheet: Sheet) -> Sheet:
    """백만원 단위 공시에서 흔한 반올림 차이."""
    return sheet.with_value(0, sheet.lines[0].shown + 1_000_000)


def _changes(original: Sheet, changed: Sheet) -> list[dict[str, str]]:
    return [
        {"row": f"R{i:02d}", "original": str(a.shown), "shown": str(b.shown)}
        for i, (a, b) in enumerate(zip(original.lines, changed.lines, strict=True), start=1)
        if a.shown != b.shown
    ]


def _numbers(finding: Finding) -> dict[str, str]:
    result = finding.recalculation
    if result is None:
        return dict.fromkeys(("reported", "computed", "difference", "tolerance"), "계산할 수 없음")
    return {
        "reported": _won(result.reported),
        "computed": _won(result.computed),
        "difference": _won(result.difference),
        "tolerance": f"{result.tolerance.normalize():,f}",
    }


def _sheet_table(sheet: Sheet, *, with_context: bool) -> str:
    other = SEP if sheet.scope is CON else CON
    header = ["행", "구분", "항목", f"당기({sheet.scope})"]
    if with_context:
        header += [f"전기({sheet.scope})", f"당기({other})"]
    rows = []
    for index, line in enumerate(sheet.lines):
        role = "합계" if line.concept == sheet.relation.total else "빼는 항목"
        if role != "합계" and line.weight > 0:
            role = "더하는 항목"
        row = [f"R{index + 1:02d}", role, line.label, _won(line.shown)]
        if with_context:
            row += [_won(line.prior), _won(line.other_scope)]
        rows.append(row)
    return _table(header, rows)


# ── 역할 3: 판정 등급 ─────────────────────────────────────────

VERDICT_TASK = """규칙 엔진의 검증 기록 하나를 보고 판정을 고른다. 위에서부터 차례로 보고 \
처음 맞는 것을 고른다.

- 검토 필요: 규칙이 D등급이다. 공식 근거가 없어 사람의 판단이 필요하다.
- 검증 불가: 합계나 비교 상대가 없거나, 세부 항목이 모두 없어 비교할 수 없다.
- 일치: 규칙을 지켰다. 금액은 차이가 허용 오차 이하이면 지킨 것이다.
- 불일치 가능성: 규칙을 어겼지만 확정할 수 없다. C등급 규칙이거나, 입력 신뢰도가 낮거나 \
(OCR, 블록 파싱 실패), 세부 항목 일부가 없다.
- 오류: A·B등급 규칙을 어겼고, 입력을 믿을 수 있고, 필요한 항목이 모두 있다.

{record}

출력 형식: {{"verdict": "<판정>", "explanation": "<근거 한 문장>"}}"""

TRUSTED = "XBRL 본문 값 (신뢰도 높음)"
SCANNED = "스캔 이미지를 OCR로 읽은 표 (신뢰도 낮음)"
BROKEN_BLOCK = "블록 태깅 주석의 HTML 표. 병합된 칸을 풀지 못함 (신뢰도 낮음)"


def _verdicts() -> Iterator[Question]:
    liabilities, income = "ifrs-full_Liabilities", OPERATING

    def injected(company: str, scope: Scope, total: str, cause: Cause) -> tuple[Sheet, Sheet]:
        original = _sheet(company, scope, total)
        return original, _inject(original, cause, in_total=False)[0]

    yield _sheet_verdict("V01", *injected("농심", CON, liabilities, Cause.PRIOR), "오류")
    yield _sheet_verdict("V02", *injected("유한양행", CON, income, Cause.TRANSPOSED), "오류")
    rounded = _sheet("삼성전자", SEP, CURRENT)
    yield _sheet_verdict("V03", rounded, _round_total(rounded), "일치")
    partial = _sheet("오뚜기", CON, NONCURRENT)
    yield _sheet_verdict("V04", partial, partial.without(1), "불일치 가능성")
    no_total = _sheet("안랩", SEP, CURRENT)
    yield _sheet_verdict("V05", no_total, no_total.without(0), "검증 불가")
    no_items = _sheet("농심", SEP, NONCURRENT_LIABILITIES)
    yield _sheet_verdict(
        "V06", no_items, no_items.without(*range(1, len(no_items.lines))), "검증 불가"
    )
    yield _sheet_verdict(
        "V07",
        *injected("삼성전자", CON, NONCURRENT, Cause.SCOPE),
        "불일치 가능성",
        trust=SCANNED,
    )
    yield _sheet_verdict(
        "V08",
        *injected("안랩", CON, OPERATING_CASH, Cause.SIGN),
        "불일치 가능성",
        trust=BROKEN_BLOCK,
    )
    clean = _sheet("유한양행", SEP, CURRENT_LIABILITIES)
    yield _sheet_verdict("V09", clean, clean, "일치", trust=SCANNED)
    yield _cash_verdict("V10", "안랩", CON, None, "일치")
    yield _cash_verdict("V11", "농심", SEP, "이웃한 두 자리를 바꿈", "오류")
    yield from _disclosure_verdicts()


def _sheet_verdict(
    question_id: str, original: Sheet, sheet: Sheet, verdict: str, *, trust: str = TRUSTED
) -> Question:
    finding = sheet.finding()
    # 신뢰도는 아직 엔진의 입력이 아니다. 신뢰도가 높은 문항은 엔진의 판정과 같아야 하고,
    # 낮은 문항은 엔진이 "오류"로 본 것만 한 단계 낮춘다.
    engine = finding.verdict
    if trust != TRUSTED and engine is Verdict.ERROR:
        engine = Verdict.POSSIBLE
    if engine != verdict:
        raise BuildError(f"{question_id}: 규칙 엔진은 {engine}, 문항은 {verdict}")
    shown = {line.concept for line in sheet.lines}
    absent = [line for line in original.lines if line.concept not in shown]
    missing = ", ".join(
        f"{line.label}{' (합계)' if line.concept == original.relation.total else ''}"
        for line in absent
    )
    numbers = _numbers(finding)
    record = "\n".join(
        (
            f"회사: {sheet.company} ({sheet.scope}, {YEAR} 회계연도)",
            "규칙: 합계는 보고서가 계산 링크베이스에 선언한 세부 항목의 합과 같아야 한다 (A등급)",
            f"입력: {trust}",
            f"없는 항목: {missing or '없음'}",
            "",
            _sheet_table(sheet, with_context=False),
            "",
            f"보고된 합계: {numbers['reported']}",
            f"다시 계산한 합계: {numbers['computed']}",
            f"차이: {numbers['difference']} / 허용 오차: ±{numbers['tolerance']}",
        )
    )
    source = _dart_source(sheet.company) | {
        "relation": sheet.relation.total,
        "facts": {line.concept: _where(line.fact) for line in original.lines},
        "removed": [line.concept for line in absent],
    }
    if not absent:
        source["changed"] = _changes(original, sheet)
    if trust != TRUSTED:
        source["note"] = "입력 신뢰도는 가정이다. 값은 XBRL에서 가져왔다"
    return _verdict_question(question_id, sheet.company, record, verdict, source)


def _cash_verdict(
    question_id: str, company: str, scope: Scope, change: str | None, verdict: str
) -> Question:
    cash_flow, balance = _fact(company, scope, CASH_END), _fact(company, scope, CASH)
    if cash_flow.value is None or cash_flow.value != balance.value:
        raise BuildError(f"{question_id}: 원문의 기말 현금이 서로 다르다")
    shown = max(_swaps(cash_flow.value)) if change else cash_flow.value
    record = "\n".join(
        (
            f"회사: {company} ({scope}, {YEAR} 회계연도)",
            "규칙: 현금흐름표의 기말 현금은 재무상태표의 현금및현금성자산과 같아야 한다 (B등급)",
            f"입력: {TRUSTED}",
            "없는 항목: 없음",
            "",
            f"현금흐름표 기말 현금: {_won(shown)}",
            f"재무상태표 현금및현금성자산: {_won(balance.value)}",
            f"차이: {_won(shown - balance.value)} / 허용 오차: ±1",
        )
    )
    source = _dart_source(company) | {
        "facts": {"cash_flow": _where(cash_flow), "balance_sheet": _where(balance)},
        "changed": change,
    }
    return _verdict_question(question_id, company, record, verdict, source)


def _disclosure_verdicts() -> Iterator[Question]:
    total, it, security = (
        "인력현황_총임직원",
        "인력현황_정보기술부문 인력(C)",
        "인력현황_정보보호부문 인력(D)",
    )
    row, data = _kisa("(주)오뚜기")
    wrong = data[security] * 100
    if not data[security] <= data[it] < wrong:
        raise BuildError("V12: 심은 값이 규칙을 어기지 않는다")
    record = (
        "회사: 오뚜기 (2026년 정보보호 공시)\n"
        "규칙: 정보보호부문 인력은 정보기술부문 인력보다 많을 수 없다 (C등급)\n"
        "입력: KISA 공시통계 Excel (신뢰도 높음)\n없는 항목: 없음\n\n"
        f"정보보호부문 인력: {wrong:g}명\n정보기술부문 인력: {data[it]:g}명\n비교 결과: 규칙 위반"
    )
    source = _kisa_source("(주)오뚜기", row) | {
        "changed": {"column": security, "original": data[security], "shown": wrong}
    }
    yield _verdict_question("V12", "오뚜기", record, "불일치 가능성", source)

    row, data = _kisa("(주) 유한양행")
    if data[it] > data[total]:
        raise BuildError("V13: 원문이 규칙을 어긴다")
    record = (
        "회사: 유한양행 (2026년 정보보호 공시)\n"
        "규칙: 정보기술부문 인력은 총임직원보다 많을 수 없다 (C등급)\n"
        "입력: KISA 공시통계 Excel (신뢰도 높음)\n없는 항목: 총임직원\n\n"
        f"정보기술부문 인력: {data[it]:g}명\n총임직원: 빈칸\n비교 결과: 비교하지 못함"
    )
    source = _kisa_source("(주) 유한양행", row) | {
        "changed": {"column": total, "original": data[total], "shown": None}
    }
    yield _verdict_question("V13", "유한양행", record, "검증 불가", source)

    budget, spent = "투자현황_정보기술부문 투자액(A)", "투자현황_정보보호부문 투자액(B)"
    ratio = "투자현황_비율(B/A)"
    for question_id, company, name in (
        ("V14", "농심", "(주)농심"),
        ("V15", "셀트리온", "(주)셀트리온"),
    ):
        row, data = _kisa(name)
        record = (
            f"회사: {company} (2026년 정보보호 공시)\n"
            "규칙: 정보보호부문 투자액으로 분류한 항목이 적절해야 한다 (D등급)\n"
            "입력: KISA 공시통계 Excel (신뢰도 높음)\n없는 항목: 없음\n\n"
            f"정보기술부문 투자액: {data[budget]:,.0f}원\n"
            f"정보보호부문 투자액: {data[spent]:,.0f}원\n공시된 비율: {data[ratio]:g}%"
        )
        yield _verdict_question(question_id, company, record, "검토 필요", _kisa_source(name, row))


def _verdict_question(
    question_id: str, company: str, record: str, verdict: str, source: dict[str, Any]
) -> Question:
    answer: Answer = VerdictAnswer(verdict=Verdict(verdict).value)
    return Question(
        id=question_id,
        kind=Kind.VERDICT,
        company=company,
        prompt=VERDICT_TASK.format(record=record),
        row_ids=tuple(f"R{i:02d}" for i in range(1, record.count("| R") + 1)),
        accept=(answer,),
        source=source,
    )


if __name__ == "__main__":
    sys.exit(main())
