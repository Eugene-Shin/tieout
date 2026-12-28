from collections.abc import Sequence
from typing import Any

from eval.corrections.market import count_bands, size_table
from worker.collectors.opendart import DartNotFoundError, ReportCode


class Client:
    """100억 원과 3조 원인 회사가 있고, 나머지는 재무정보가 없다."""

    def __init__(self) -> None:
        self.asked: list[Sequence[str]] = []

    def report_rows(
        self, endpoint: str, corp_code: str, year: int, report_code: ReportCode
    ) -> list[dict[str, str]]:
        self.asked.append(corp_code.split(","))
        if "00000001" not in corp_code:
            raise DartNotFoundError("013", "조회된 데이타가 없습니다.")
        names = ("corp_code", "account_nm", "fs_div", "thstrm_amount")
        rows = [
            ("00000001", "자산총계", "OFS", "10,000,000,000"),
            ("00000002", "자산총계", "OFS", "1"),
            ("00000002", "자산총계", "CFS", "3,000,000,000,000"),
            ("00000002", "부채총계", "CFS", "5"),
            ("00000003", "자산총계", "CFS", "-"),
        ]
        return [dict(zip(names, row, strict=True)) for row in rows]


def test_counts_companies_by_consolidated_assets() -> None:
    client = Client()
    corps = [f"{number:08d}" for number in range(1, 26)]
    assert count_bands(client, corps, 2023) == {"1천억 원 미만": 1, "2조 원 이상": 1}
    assert [len(asked) for asked in client.asked] == [20, 5]


def _row(assets: str, year: int) -> dict[str, Any]:
    return {"assets": assets, "report": f"[기재정정]사업보고서 ({year}.12)"}


def test_correction_share_is_compared_with_the_market_of_the_same_year() -> None:
    market = {
        "2022": {"1천억 원 미만": 50, "2조 원 이상": 50},
        "2023": {"1천억 원 미만": 30, "2조 원 이상": 10},
    }
    small, large = "1", "9000000000000"
    rows = [_row(small, 2022), _row(small, 2023), _row(small, 2023), _row(large, 2022)]
    table = size_table([*rows, _row(small, 2012)], market)
    # 기대 비중은 (50 + 75 + 75 + 50) / 4 = 62.5%.
    assert "| 1천억 원 미만 | 3 (75%, 30~95%) | 62% | 1.2배 |" in table
    assert "| 2조 원 이상 | 1 (25%, 5~70%) | 38% | 0.7배 |" in table
    assert "1건은 그해의 상장사 자산 자료가 없어 뺐다" in table
