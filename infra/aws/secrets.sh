#!/bin/bash
# 비밀 값을 AWS(SSM Parameter Store, 암호화)에 넣는다. AWS CloudShell에서 돌린다: bash secrets.sh
# 값은 화면, 명령 기록, 프로세스 목록에 남지 않고, 잠깐 쓰는 파일은 지운다. 다시 돌리면 바꿀 값만 넣고 나머지는 Enter로 넘긴다.
set -euo pipefail
region=ap-southeast-2
umask 077
request=$(mktemp)
trap 'rm -f "$request"' EXIT
existing=$(aws ssm describe-parameters --region $region \
  --parameter-filters Key=Path,Option=Recursive,Values=/tieout/secret --query 'Parameters[].Name' --output text)

put() { # 이름 (값은 표준 입력)
  jq -Rs --arg name "/tieout/secret/$1" \
    '{Name: $name, Value: rtrimstr("\n"), Type: "SecureString", Overwrite: true}' > "$request"
  aws ssm put-parameter --region $region --cli-input-json "file://$request" > /dev/null
  : > "$request"
}

has() { grep -qw "/tieout/secret/$1" <<< "$existing"; }

# 서버 안에서만 쓰는 비밀번호. 처음 한 번 만들고 다시는 바꾸지 않는다.
for name in POSTGRES_PASSWORD TIEOUT_DB_PASSWORD TIEOUT_WORKER_DB_PASSWORD TIEOUT_SITE_PASSWORD; do
  has $name || { openssl rand -hex 24 | put $name; echo "$name 만듦"; }
done
has TIEOUT_TOKEN_KEY || { openssl rand -base64 32 | put TIEOUT_TOKEN_KEY; echo "TIEOUT_TOKEN_KEY 만듦"; }

ask() { # 이름 설명
  local value state=없음
  if has "$1"; then state=있음; fi
  read -rsp "$2 [지금: $state, 넘기려면 Enter]: " value
  echo
  if [ -n "$value" ]; then
    printf '%s' "$value" | put "$1"
    echo "$1 저장함"
  fi
}

read -rp "사이트 비밀번호를 새로 만들까요? [y, 넘기려면 Enter]: " again
if [ "$again" = y ]; then openssl rand -hex 24 | put TIEOUT_SITE_PASSWORD; echo "TIEOUT_SITE_PASSWORD 새로 만듦"; fi
ask OPENDART_API_KEY "OpenDART 인증키"
ask TIEOUT_MODEL_KEY "Gemini API 키"
ask TIEOUT_NAVER_CLIENT_ID "네이버 Client ID"
ask TIEOUT_NAVER_CLIENT_SECRET "네이버 Client Secret"
ask TIEOUT_KAKAO_CLIENT_ID "카카오 REST API 키"
ask TIEOUT_KAKAO_CLIENT_SECRET "카카오 Client Secret"
ask TIEOUT_GOOGLE_CLIENT_ID "Google 클라이언트 ID"
ask TIEOUT_GOOGLE_CLIENT_SECRET "Google 클라이언트 보안 비밀번호"
