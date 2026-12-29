"""접속을 막을 나라의 IP 범위를 Caddy가 읽는 파일로 바꾼다. blocked.sh가 부른다.

Gemini API 약관은 유럽경제지역, 스위스, 영국의 이용자에게 유료 서비스만 제공하게 한다.
표준 입력은 `1.0.0.0/24,AU` 모양의 줄이다. 이상한 줄이 있거나 결과가 너무 적으면
있던 파일을 그대로 둔다.
"""

import csv
import ipaddress
import sys
from pathlib import Path

# EU 27개국, 아이슬란드·리히텐슈타인·노르웨이, 스위스, 영국, EU에 속하지만 코드가 따로 있는 지역.
_CODES = """
AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE
IS LI NO CH GB AX GF GP MF MQ RE YT
"""
COUNTRIES = frozenset(_CODES.split())


def main(target: Path, least: int) -> None:
    ranges = [ipaddress.IPv4Network(row[0]) for row in csv.reader(sys.stdin) if row[1] in COUNTRIES]
    merged = list(ipaddress.collapse_addresses(ranges))
    if len(merged) < least:
        sys.exit(f"막을 범위가 {len(merged)}개뿐이다. 받은 목록이 온전하지 않다.")
    lines = ["@blocked {", *(f"\tremote_ip {found}" for found in merged), "}"]
    new = target.with_suffix(".new")
    new.write_text("\n".join(lines) + "\n")
    new.chmod(0o644)
    new.replace(target)


if __name__ == "__main__":
    main(Path(sys.argv[1]), int(sys.argv[2]))
