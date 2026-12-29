#!/bin/sh
# 서버에서 버전 하나를 띄운다: sh infra/server/deploy.sh <커밋 해시>
# 새 버전이 뜨지 않으면 앞 버전으로 돌아간다. SSM 문서 tieout-deploy가 부른다(infra/aws/main.tf).
set -eu
umask 077
version=$1
# shellcheck source=infra/server/lib.sh
. infra/server/lib.sh

echo "설정 읽기"
# 이름=값. 값은 작은따옴표로 감싸 compose가 $를 풀지 않게 한다.
for path in config secret; do
  aws ssm get-parameters-by-path --region ap-southeast-2 --path "/tieout/$path" --with-decryption --output json
done |
  jq -r '.Parameters[] | (.Name | split("/") | last) as $n
    | if (.Value | test("[\u0027\n]")) then error("\($n): 따옴표나 줄바꿈은 쓸 수 없다")
      else "\($n)=\u0027\(.Value)\u0027" end' > "$HOME_DIR/secret.env"
password=$(sed -n "s/^TIEOUT_SITE_PASSWORD='\(.*\)'$/\1/p" "$HOME_DIR/secret.env")
[ -n "$password" ] || { echo "TIEOUT_SITE_PASSWORD가 없다. infra/aws/secrets.sh를 먼저 돌린다." >&2; exit 1; }
hash=$(printf '%s\n' "$password" | docker run --rm -i --network none caddy:2-alpine caddy hash-password --bcrypt-cost 10)
{
  grep -v '^#' infra/server/service.env
  grep -v '^TIEOUT_SITE_PASSWORD=' "$HOME_DIR/secret.env"
  echo "TIEOUT_SITE_HASH='$hash'"
  echo "TIEOUT_REGISTRY=$TIEOUT_REGISTRY"
  echo "TIEOUT_BUCKET=$TIEOUT_BUCKET"
  echo "TIEOUT_VERSION=$version"
  echo "TIEOUT_HOME=$HOME_DIR"
} > "$HOME_DIR/next.env"
rm "$HOME_DIR/secret.env"
domain=$(sed -n "s/^TIEOUT_DOMAIN='\(.*\)'$/\1/p" "$HOME_DIR/next.env")
[ -n "$domain" ] || { echo "TIEOUT_DOMAIN을 읽지 못했다. 테라폼 apply가 끝났는지 본다." >&2; exit 1; }
# 키가 없으면 워커는 떠 있어도 AI 분석이 끝나지 않는다.
if grep -q '^TIEOUT_MODEL=.' "$HOME_DIR/next.env" && ! grep -q "^TIEOUT_MODEL_KEY='." "$HOME_DIR/next.env"; then
  echo "TIEOUT_MODEL_KEY가 없다. infra/aws/secrets.sh로 넣거나 service.env의 TIEOUT_MODEL을 비운다." >&2
  exit 1
fi

# worker와 reader의 상태. 켜지자마자 죽는 것은 다시 켜진 횟수로 안다.
workers() {
  # shellcheck disable=SC2046
  docker inspect --format '{{.State.Status}} {{.RestartCount}}' $(compose ps -aq worker reader)
}

# 화면과 백엔드가 밖에서 쓰는 주소로 답하고 worker와 reader가 15초 동안 멀쩡한지 5분까지 본다.
# 첫 인증서는 1~2분 걸린다.
healthy() {
  until=$(($(date +%s) + ${TIEOUT_HEALTH_SECONDS:-300}))
  while [ "$(date +%s)" -lt "$until" ]; do
    sleep 5
    ok=yes
    for path in / /api/rules; do
      # 비밀번호가 프로세스 목록에 보이지 않게 표준 입력으로 준다.
      # shellcheck disable=SC2086
      printf 'user = "tieout:%s"\n' "$password" |
        curl -fsS -o /dev/null -m 10 -K - ${TIEOUT_CURL_OPTIONS:-} \
          --resolve "$domain:443:127.0.0.1" "https://$domain$path" 2> /dev/null || ok=
    done
    [ -n "$ok" ] || continue
    before=$(workers)
    sleep 15
    [ "$(workers)" = "$before" ] && [ "$(echo "$before" | grep -c '^running ')" = 2 ] && return 0
  done
  return 1
}

start() {
  compose up -d --remove-orphans && healthy
}

previous=
if [ -L "$HOME_DIR/current" ]; then # 한 번이라도 뜬 적이 있으면
  previous=$(readlink "$HOME_DIR/current")
  cp "$HOME_DIR/.env" "$HOME_DIR/previous.env"
  echo "배포 전 백업"
  (cd "$previous" && backup before-deploy)
fi

echo "이미지 받기"
aws ecr get-login-password --region ap-southeast-2 |
  docker login --username AWS --password-stdin "$TIEOUT_REGISTRY" > /dev/null
sh infra/server/blocked.sh
journald=/etc/systemd/journald.conf.d/tieout.conf
if ! cmp -s infra/server/journald.conf "$journald"; then
  install -D -m 644 infra/server/journald.conf "$journald"
  systemctl restart systemd-journald
fi
mv "$HOME_DIR/next.env" "$HOME_DIR/.env"
if compose pull -q && start; then
  ln -sfn "$PWD" "$HOME_DIR/current"
  install -m 644 infra/server/tieout-*.service infra/server/tieout-*.timer /etc/systemd/system/
  systemctl daemon-reload
  systemctl enable --now tieout-backup.timer tieout-blocked.timer
  docker image prune -af --filter until=720h > /dev/null
  echo "배포 끝: $version https://$domain"
  exit 0
fi

echo "새 버전이 뜨지 않았다. 최근 로그:" >&2
# 이 출력은 GitHub에 90일 남으므로 IP를 지운다. 원래 기록은 서버에서 본다.
compose logs --tail 20 api worker reader proxy 2>&1 | sed -E 's/[0-9]{1,3}(\.[0-9]{1,3}){3}/(IP)/g' >&2 || true
if [ -n "$previous" ]; then
  mv "$HOME_DIR/previous.env" "$HOME_DIR/.env"
  cd "$previous"
  start && echo "앞 버전으로 되돌렸다" >&2
fi
exit 1
