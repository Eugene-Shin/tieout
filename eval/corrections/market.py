"""상장사의 자산총계 분포를 세어, 어느 크기의 회사가 재무제표를 더 자주 고치는지 본다.

    uv run python -m eval.corrections.market --years 2015 2016 --out data/corrections/market.json

회사마다의 금액은 저장하지 않고 구간별 회사 수만 남긴다. 상장폐지된 회사도 그해에 보고서를 냈으면
센다. OpenDART의 주요 계정은 2015 사업연도부터 있다. 인증키는 환경 변수 OPENDART_API_KEY로만 받는다.
"""

import argparse
import json
import os
import re
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from functools import partial
from itertools import batched
from pathlib import Path
from typing import Any, Protocol

from eval.corrections.collect import RAW
from eval.intervals import rate
from worker.collectors.opendart import DartNotFoundError, OpenDartClient, ReportCode

_BANDS = (
    (1_000, "1천억 원 미만"),
    (5_000, "1천억~5천억 원"),
    (20_000, "5천억~2조 원"),
)
LARGEST = "2조 원 이상"
# 한 번에 물을 회사 수. 저장하는 파일 이름에 고유번호가 모두 들어가 100개는 너무 길다.
_BATCH = 20


class Client(Protocol):
    def report_rows(
        self, endpoint: str, corp_code: str, year: int, report_code: ReportCode
    ) -> list[dict[str, str]]: ...


def size_band(assets: str | None) -> str:
    if assets is None:
        return "알 수 없음"
    hundred_million = Decimal(assets) / 10**8
    return next((name for limit, name in _BANDS if hundred_million < limit), LARGEST)


def count_bands(client: Client, corps: Sequence[str], year: int) -> dict[str, int]:
    """그해 사업보고서의 자산총계로 센 구간별 회사 수. 연결이 있으면 연결을 쓴다."""
    with ThreadPoolExecutor(4) as pool:
        found = pool.map(partial(_assets, client, year), batched(corps, _BATCH, strict=False))
        return dict(Counter(size_band(value) for assets in found for value in assets.values()))


def _assets(client: Client, year: int, corps: Sequence[str]) -> dict[str, str]:
    try:
        rows = client.report_rows("fnlttMultiAcnt", ",".join(corps), year, ReportCode.ANNUAL)
    except DartNotFoundError:
        return {}
    assets: dict[str, str] = {}
    for row in rows:
        amount = row["thstrm_amount"].replace(",", "")
        if row["account_nm"] != "자산총계" or not amount.isdigit():
            continue
        if row["fs_div"] == "CFS" or row["corp_code"] not in assets:
            assets[row["corp_code"]] = amount
    return assets


def size_table(rows: Sequence[Mapping[str, Any]], market: Mapping[str, Mapping[str, int]]) -> str:
    """고친 공시의 크기별 비중을 같은 해 상장사의 비중과 비교한다."""
    years = [_year(row["report"]) for row in rows]
    used = [(row, market[year]) for row, year in zip(rows, years, strict=True) if year in market]
    corrected = Counter(size_band(row["assets"]) for row, _ in used)
    lines = [
        "| 회사 크기 | 고친 공시 | 같은 해 상장사 비중 | 고친 비중 ÷ 상장사 비중 |",
        "|---|---|---:|---:|",
    ]
    for name in (*(name for _, name in _BANDS), LARGEST):
        if not used:
            break
        # 해마다 분포가 달라, 고친 공시가 나온 해의 비중을 평균한다.
        expected = sum(bands.get(name, 0) / sum(bands.values()) for _, bands in used) / len(used)
        ratio = f"{corrected[name] / len(used) / expected:.1f}배" if expected else "-"
        lines.append(f"| {name} | {rate(corrected[name], len(used))} | {expected:.0%} | {ratio} |")
    if left := len(rows) - len(used):
        lines += ["", f"{left}건은 그해의 상장사 자산 자료가 없어 뺐다."]
    return "\n".join(lines)


def _year(report_name: str) -> str:
    match = re.search(r"\((\d{4})\.\d{2}\)", report_name)
    return match[1] if match else ""


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--years", type=int, nargs="+", required=True, help="사업연도")
    parser.add_argument("--out", type=Path, required=True)
    options = parser.parse_args(arguments)
    with OpenDartClient(os.environ["OPENDART_API_KEY"], RAW) as client:
        corps = [corp.corp_code for corp in client.corp_codes() if corp.stock_code]
        market = {}
        for year in options.years:
            market[str(year)] = count_bands(client, corps, year)
            print(year, market[str(year)], flush=True)
    options.out.parent.mkdir(parents=True, exist_ok=True)
    options.out.write_text(json.dumps(market, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
