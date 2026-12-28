"""상장사 정기보고서의 기재정정을 무작위 순서로 살펴, 재무제표를 고친 것의 전후 XBRL을 받는다.

    uv run python -m eval.corrections.collect --begin 2012 --end 2026 --count 3000

- 순서는 고정된 씨앗으로 섞는다. 어디서 멈춰도 앞에서부터 살펴본 것이 전체의 무작위 표본이다.
- 살펴본 결과는 `data/corrections/collected.jsonl`에 한 줄씩 남기고, 다시 실행하면 이어서 한다.
- 정정이 여러 번이면 바로 앞에 접수한 것을 "고치기 전"으로 본다.
"""

import argparse
import json
import os
import random
import re
import sys
import threading
from collections import defaultdict
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from enum import StrEnum
from itertools import pairwise
from pathlib import Path

from eval.corrections.notice import NoticeFormatError, decode_document, read_notice
from worker.collectors.opendart import (
    DartNotFoundError,
    DartQuotaError,
    Filing,
    OpenDartClient,
    ReportCode,
)

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw" / "opendart"
COLLECTED = ROOT / "data" / "corrections" / "collected.jsonl"

SEED = 20261228
# OpenDART는 연결마다 느리다. 다른 작업과 나눠 쓰도록 4개까지만 연다.
CONNECTIONS = 4
DETAIL_TYPES = {"사업보고서": "A001", "반기보고서": "A002", "분기보고서": "A003"}


class Status(StrEnum):
    PAIR = "전후 XBRL 있음"
    NOT_STATEMENT = "재무제표 정정 아님"
    NO_NOTICE = "정정신고서를 읽을 수 없음"
    NO_AFTER = "정정분 XBRL 없음"
    NO_BEFORE = "고치기 전 XBRL 없음"


@dataclass(frozen=True, slots=True)
class Collected:
    status: Status
    corp_code: str
    corp_name: str
    report_name: str
    # 정정공시의 접수번호와, 바로 앞에 접수한 공시의 접수번호.
    after: str
    before: str | None


def report_title(filing: Filing) -> str:
    """말머리를 뗀 보고서 이름. 예: "사업보고서 (2025.12)"."""
    return re.sub(r"^\s*(\[[^\]]*\]\s*)*", "", filing.report_name).strip()


def chains(filings: Iterable[Filing]) -> dict[str, tuple[Filing, ...]]:
    """접수번호마다 같은 회사·같은 보고서로 그보다 먼저 접수한 공시를 최근 것부터 돌려준다."""
    groups: dict[tuple[str, str], dict[str, Filing]] = defaultdict(dict)
    for filing in filings:
        groups[(filing.corp_code, report_title(filing))][filing.rcept_no] = filing
    earlier: dict[str, tuple[Filing, ...]] = {}
    for group in groups.values():
        ordered = [group[rcept_no] for rcept_no in sorted(group)]
        for index, filing in enumerate(ordered):
            earlier[filing.rcept_no] = tuple(reversed(ordered[:index]))
    return earlier


def sample_order(filings: Iterable[Filing]) -> list[Filing]:
    """본문을 고친 정정([기재정정])만 골라 고정된 무작위 순서로 돌려준다."""
    targets = {f.rcept_no: f for f in filings if f.report_name.strip().startswith("[기재정정]")}
    ordered = [targets[rcept_no] for rcept_no in sorted(targets)]
    random.Random(SEED).shuffle(ordered)  # noqa: S311 - 표본 순서일 뿐 보안과 무관하다
    return ordered


def collect_one(client: OpenDartClient, filing: Filing, earlier: Sequence[Filing]) -> Collected:
    def result(status: Status, before: str | None = None) -> Collected:
        return Collected(
            status,
            filing.corp_code,
            filing.corp_name,
            filing.report_name,
            filing.rcept_no,
            before,
        )

    try:
        source = client.correction_notice(filing.rcept_no).read_bytes()
        notice = read_notice(decode_document(source))
    except (DartNotFoundError, NoticeFormatError):
        return result(Status.NO_NOTICE)
    if not notice.touches_statements:
        return result(Status.NOT_STATEMENT)
    if not _has_xbrl(client, filing):
        return result(Status.NO_AFTER)
    for candidate in earlier:
        if _has_xbrl(client, candidate):
            return result(Status.PAIR, candidate.rcept_no)
    return result(Status.NO_BEFORE)


def _has_xbrl(client: OpenDartClient, filing: Filing) -> bool:
    try:
        client.xbrl(filing.rcept_no, report_code(filing))
    except DartNotFoundError:
        return False
    return True


def report_code(filing: Filing) -> ReportCode:
    """OpenDART는 접수번호만으로 파일을 찾으므로, 12월 결산이 아닌 회사의 분기가 어긋나도 된다."""
    title = report_title(filing)
    if title.startswith("사업"):
        return ReportCode.ANNUAL
    if title.startswith("반기"):
        return ReportCode.HALF
    return ReportCode.Q1 if ".03" in title else ReportCode.Q3


def load_collected(path: Path) -> list[Collected]:
    if not path.is_file():
        return []
    rows = (json.loads(line) for line in path.read_text(encoding="utf-8").splitlines())
    return [Collected(**{**row, "status": Status(row["status"])}) for row in rows]


def listed_filings(client: OpenDartClient, begin: int, end: int) -> list[Filing]:
    """상장된 적이 있는 회사의 정기보고서. 상장폐지된 회사를 빼면 큰 오류가 빠지므로 넣는다."""
    return [
        filing
        for year in range(begin, end + 1)
        for start, stop in _quarters(year)
        for detail_type in DETAIL_TYPES.values()
        for filing in client.filings(start, stop, detail_type=detail_type)
        if filing.stock_code is not None
    ]


def _quarters(year: int) -> list[tuple[date, date]]:
    starts = [date(year, month, 1) for month in (1, 4, 7, 10)] + [date(year + 1, 1, 1)]
    return [(a, b - timedelta(days=1)) for a, b in pairwise(starts)]


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="정정공시의 전후 짝을 모은다")
    parser.add_argument("--begin", type=int, default=2012, help="접수 연도 시작")
    parser.add_argument("--end", type=int, default=2026, help="접수 연도 끝")
    parser.add_argument("--count", type=int, required=True, help="살펴볼 정정공시 수")
    options = parser.parse_args(arguments)

    with OpenDartClient(os.environ["OPENDART_API_KEY"], RAW) as client:
        filings = listed_filings(client, options.begin, options.end)
        earlier = chains(filings)
        done = {row.after for row in load_collected(COLLECTED)}
        targets = [f for f in sample_order(filings)[: options.count] if f.rcept_no not in done]
        print(f"살펴볼 정정공시 {len(targets)}건 (이미 살펴본 것 {len(done)}건)", flush=True)
        COLLECTED.parent.mkdir(parents=True, exist_ok=True)
        lock, stop = threading.Lock(), threading.Event()

        def work(filing: Filing) -> None:
            if stop.is_set():
                return
            try:
                row = collect_one(client, filing, earlier[filing.rcept_no])
            except DartQuotaError:
                stop.set()
                raise
            with lock, COLLECTED.open("a", encoding="utf-8") as file:
                file.write(json.dumps(asdict(row), ensure_ascii=False) + "\n")

        with ThreadPoolExecutor(CONNECTIONS) as pool:
            failures = [f.exception() for f in [pool.submit(work, target) for target in targets]]
    problems = [str(failure) for failure in failures if failure is not None]
    print(f"끝. 실패 {len(problems)}건 {problems[:3]}", flush=True)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
