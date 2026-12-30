#!/bin/bash
# 비밀 값을 AWS(SSM Parameter Store, 암호화)에 넣는다. AWS CloudShell에서 돌린다: bash secrets.sh
# 값은 명령 기록과 프로세스 목록에 남지 않고, 잠깐 쓰는 파일은 지운다. 화면에는 운영 화면 인증 열쇠만 한 번 보인다. 다시 돌리면 바꿀 값만 넣고 나머지는 Enter로 넘긴다.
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
for name in POSTGRES_PASSWORD TIEOUT_DB_PASSWORD TIEOUT_WORKER_DB_PASSWORD; do
  has $name || { openssl rand -hex 24 | put $name; echo "$name 만듦"; }
done
has TIEOUT_TOKEN_KEY || { openssl rand -base64 32 | put TIEOUT_TOKEN_KEY; echo "TIEOUT_TOKEN_KEY 만듦"; }

# 운영 화면의 인증번호를 만드는 열쇠. 휴대폰 인증 앱에 넣을 때 이 화면에만 한 번 보인다.
read -rp "운영 화면 인증 열쇠를 새로 만들까요? [y, 넘기려면 Enter]: " again
if [ "$again" = y ]; then
  key=$(openssl rand 20 | base32)
  printf '%s' "$key" | put TIEOUT_OPERATOR_KEY
  echo "인증 앱에서 '설정 키 입력', '시간 기준'을 고르고 넣는다: $key"
  read -rp "앱에 여섯 자리 번호가 보이면 Enter: " _
  clear
fi

# 커넥터 심사자가 쓰는 비밀번호. 해시만 저장하고 비밀번호는 이 화면에만 한 번 보인다. 심사가 끝나면 끈다.
state=꺼짐
if has TIEOUT_REVIEW_HASH; then state=켜짐; fi
read -rp "심사용 로그인 [지금: $state, on 켜기(새 비밀번호), off 끄기, 넘기려면 Enter]: " review
if [ "$review" = on ] && has TIEOUT_REVIEW_HASH; then
  echo "이미 켜져 있다. 비밀번호를 바꾸려면 먼저 off로 하고 release해 앞 비밀번호로 연 브라우저와 앱을 끊는다."
elif [ "$review" = on ]; then
  password=$(openssl rand -hex 20)
  printf '%s' "$password" | sha256sum | cut -d ' ' -f 1 | put TIEOUT_REVIEW_HASH
  echo "심사 신청서에 넣을 비밀번호: $password"
  read -rp "옮겨 적었으면 Enter: " _
  clear
elif [ "$review" = off ] && has TIEOUT_REVIEW_HASH; then
  aws ssm delete-parameter --region $region --name /tieout/secret/TIEOUT_REVIEW_HASH
  echo "껐다. release를 돌려야 반영된다."
fi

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

ask OPENDART_API_KEY "OpenDART 인증키"
ask TIEOUT_MODEL_KEY "Gemini API 키"
ask TIEOUT_NAVER_CLIENT_ID "네이버 Client ID"
ask TIEOUT_NAVER_CLIENT_SECRET "네이버 Client Secret"
ask TIEOUT_KAKAO_CLIENT_ID "카카오 REST API 키"
ask TIEOUT_KAKAO_CLIENT_SECRET "카카오 Client Secret"
ask TIEOUT_GOOGLE_CLIENT_ID "Google 클라이언트 ID"
ask TIEOUT_GOOGLE_CLIENT_SECRET "Google 클라이언트 보안 비밀번호"
