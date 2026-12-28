"""학습 회사의 이전 연도 사업보고서를 받는다.

    uv run python -m training.datasets.earlier --companies sample-300.json \\
        --exclude exclude.json --years 2025 2024 --out data/training/earlier.json

평가에 쓰는 회사는 받지 않는다. 그 해에 정정공시가 있으면 정정 전후 모두 평가 자료라 받지 않는다.
받은 파일은 data/raw/opendart/xbrl/에 저장되고, 다시 돌리면 이미 받은 것은 건너뛴다.
인증키는 환경 변수 OPENDART_API_KEY로만 받는다.
"""

import argparse
import json
import os
import sys
import threading
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import Any

from worker.collectors.opendart import (
    DartError,
    DartQuotaError,
    Filing,
    OpenDartClient,
    ReportCode,
)

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw" / "opendart"
ANNUAL = "A001"
CONNECTIONS = 8
# 같은 인증키를 정정공시 모으기와 나눠 쓴다. 하루 한도(약 20,000건)의 일부만 쓴다.
DAILY_LIMIT = 5_000


def choose(filings: Iterable[Filing], years: Sequence[int]) -> list[dict[str, Any]]:
    """접수 연도마다 사업보고서 하나. 정정이 있거나 보고서가 둘인 해는 뺀다."""
    by_year: dict[int, list[Filing]] = {year: [] for year in years}
    for filing in filings:
        year = int(filing.received[:4])
        if year in by_year and "사업보고서" in filing.report_name:
            by_year[year].append(filing)
    chosen = []
    for year in years:
        found = by_year[year]
        if len(found) == 1 and not found[0].is_correction:
            chosen.append({"corp": found[0].corp_code, "rcept": found[0].rcept_no, "year": year})
    return chosen


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--companies", type=Path, action="append", required=True)
    parser.add_argument("--exclude", type=Path, action="append", default=[])
    parser.add_argument("--years", type=int, nargs="+", required=True, help="접수 연도")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    excluded = {row["corp"] for path in args.exclude for row in _rows(path)}
    corps = sorted({row["corp"] for path in args.companies for row in _rows(path)} - excluded)
    begin, end = date(min(args.years), 1, 1), date(max(args.years), 12, 31)
    chosen: list[dict[str, Any]] = []
    lock, stop = threading.Lock(), threading.Event()
    with OpenDartClient(os.environ["OPENDART_API_KEY"], RAW, daily_limit=DAILY_LIMIT) as client:

        def has_xbrl(row: dict[str, Any]) -> bool:
            try:
                client.xbrl(row["rcept"], ReportCode.ANNUAL)
            except DartQuotaError:
                raise
            except DartError as error:
                # XBRL이 없는 보고서가 있다. 그 회사의 그 해만 빠진다.
                print(f"건너뜀 {row['rcept']}: {error}", file=sys.stderr, flush=True)
                return False
            return True

        def fetch(corp: str) -> None:
            if stop.is_set():
                return
            try:
                filings = client.filings(begin, end, corp_code=corp, detail_type=ANNUAL)
                rows = [row for row in choose(list(filings), args.years) if has_xbrl(row)]
            except DartQuotaError:
                stop.set()
                raise
            with lock:
                chosen.extend(rows)
                if len(chosen) % 100 < len(rows):
                    print(f"받음 {len(chosen)}건", flush=True)

        with ThreadPoolExecutor(CONNECTIONS) as pool:
            failures = [f.exception() for f in [pool.submit(fetch, corp) for corp in corps]]
    chosen.sort(key=lambda row: (row["corp"], -row["year"]))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(chosen, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    problems = [str(failure) for failure in failures if failure is not None]
    print(f"회사 {len(corps)}곳, 공시 {len(chosen)}건, 실패 {len(problems)}건 {problems[:3]}")
    return 1 if problems else 0


def _rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    return rows


if __name__ == "__main__":
    sys.exit(main())
