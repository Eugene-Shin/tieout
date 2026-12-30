#!/bin/sh
# 유럽경제지역·스위스·영국의 접속을 막는 목록을 새로 받는다: sh infra/server/blocked.sh
# deploy.sh와 tieout-blocked.timer가 부른다. 받지 못하면 있던 목록을 쓰고, 처음부터 없으면 실패한다.
set -eu
# shellcheck source=infra/server/lib.sh
. infra/server/lib.sh
# 나라별 IP 목록(PDDL, 매일 갱신). https://github.com/sapics/ip-location-db
source=https://github.com/sapics/ip-location-db/releases/download/latest/user-country-ipv4-cidr.csv
list=$HOME_DIR/blocked/ranges.caddy

# 컨테이너 안의 이용자가 읽어야 한다. 비밀이 아니다.
install -d -m 755 "$HOME_DIR/blocked"
file=$(mktemp)
trap 'rm -f "$file"' EXIT
if curl -fsSL --proto =https --retry 3 -m 120 -o "$file" "${TIEOUT_BLOCKED_SOURCE:-$source}" &&
  python3 -I infra/server/blocked.py "$list" 50000 < "$file"; then
  # 방문한 나라를 세는 api도 같은 목록을 쓴다.
  install -m 644 "$file" "$HOME_DIR/blocked/countries.new"
  mv "$HOME_DIR/blocked/countries.new" "$HOME_DIR/blocked/countries.csv"
  echo "접속을 막을 IP 목록을 새로 받음"
else
  [ -s "$list" ] || { echo "접속을 막을 IP 목록을 받지 못했다." >&2; exit 1; }
  echo "IP 목록을 새로 받지 못해 $(date -r "$list" +%F)의 것을 쓴다." >&2
fi
