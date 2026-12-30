#!/usr/bin/env bash
# 사이트가 도는지 밖에서 본다. 문제가 있으면 1로 끝나고, GitHub가 실패한 작업을 메일로 알린다.
# 쓰는 법: TIEOUT_DOMAIN=example.kr infra/watch.sh
set -euo pipefail

SITE=https://${TIEOUT_DOMAIN:?}
TRIES=${TRIES:-4}
WAIT=${WAIT:-30}

code_of() {
  # 연결하지 못하면 000이다.
  curl --silent --output /dev/null --max-time 20 --write-out '%{http_code}' "$1" || true
}

# robots.txt와 상태는 사이트 비밀번호 없이 열린다(infra/server/Caddyfile). 451은 접속을 막는 지역에서 본 것이다.
problem_of() {
  local web status
  web=$(code_of "$SITE/robots.txt")
  case $web in
    200 | 451) ;;
    *) echo "화면이 열리지 않습니다($web)." && return ;;
  esac
  status=$(code_of "$SITE/api/status")
  case $status in
    200 | 451) ;;
    503) echo "검증이 멈췄거나 많이 실패하고 있습니다. 운영 화면의 실패를 확인해 주세요." ;;
    *) echo "API 서버가 답하지 않습니다($status)." ;;
  esac
}

# 배포하는 사이나 잠깐 끊긴 것은 알리지 않는다.
for ((try = 1; try <= TRIES; try++)); do
  problem=$(problem_of)
  if [[ -z $problem ]]; then
    echo "정상입니다."
    exit 0
  fi
  echo "$try번째: $problem"
  if ((try < TRIES)); then sleep "$WAIT"; fi
done
echo "::error title=사이트 장애::$problem"
exit 1
