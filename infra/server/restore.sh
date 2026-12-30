#!/bin/sh
# 백업으로 DB를 되돌린다: sh infra/server/restore.sh backups/이름.dump [all]
# 다른 이름의 DB에 모두 푼 다음에 바꾼다. 파일이 깨졌으면 지금 DB를 그대로 두고 멈춘다.
# 백업한 뒤에 지운 계정과 연결을 끊은 로그인이 되살아나지 않게, 지금 DB에 없는 것은 백업에서도 지운다.
# 지금 DB에 계정이 없는 새 서버이거나 계정이 잘못 지워져 되돌리는 것이면 all을 붙인다.
set -eu
umask 077
cd "${TIEOUT_HOME:-/opt/tieout}/current"
# shellcheck source=infra/server/lib.sh
. infra/server/lib.sh
export TIEOUT_BUCKET
TIEOUT_BUCKET=$(sed -n 's/^TIEOUT_BUCKET=//p' "$HOME_DIR/.env")

case "${2:-}" in "" | all) ;; *) echo "두 번째 값은 all만 쓸 수 있다." >&2; exit 1 ;; esac

sql() {
  compose exec -T db psql -q -v ON_ERROR_STOP=1 -h 127.0.0.1 -U postgres "$@"
}

file=$(mktemp)
logins=$(mktemp)
log=$(mktemp)
# 어디서 멈추든 서비스를 다시 켜고, 풀어 둔 백업을 남기지 않는다. 지금 DB가 없으면 그것이 유일하므로 둔다.
finish() {
  rm -f "$file" "$logins" "$log"
  compose up -d
  if sql -d tieout -c 'SELECT 1' < /dev/null > /dev/null; then
    sql -c 'DROP DATABASE IF EXISTS tieout_restore' < /dev/null
  fi
}
trap finish EXIT
aws s3 cp --only-show-errors "s3://$TIEOUT_BUCKET/$1" "$file"
sql <<'SQL'
DROP DATABASE IF EXISTS tieout_restore;
CREATE DATABASE tieout_restore OWNER tieout;
REVOKE ALL ON DATABASE tieout_restore FROM PUBLIC;
GRANT CONNECT ON DATABASE tieout_restore TO tieout_worker;
SQL
compose exec -T db pg_restore -h 127.0.0.1 -U postgres -d tieout_restore --exit-on-error < "$file"
compose stop api worker
backup before-restore
if [ "${2:-}" != all ]; then
  # 중간에 끊긴 목록으로 지우지 않게 파일에 다 받은 다음에 쓴다.
  sql -d tieout -c 'COPY (SELECT provider, subject, account_id FROM login) TO STDOUT' < /dev/null > "$logins"
  [ -s "$logins" ] || { echo "지금 DB에 계정이 없다. 백업의 계정을 모두 살리려면 뒤에 all을 붙인다." >&2; exit 1; }
  {
    echo 'CREATE TEMP TABLE kept (provider text, subject text, account_id uuid);'
    echo 'COPY kept FROM STDIN;'
    cat "$logins"
    echo '\.'
    echo 'DELETE FROM login WHERE (provider, subject, account_id) NOT IN (SELECT provider, subject, account_id FROM kept);'
    # 로그인을 바꿔 연결한 계정은 남기고 새 로그인을 이어 준다.
    echo 'INSERT INTO login (provider, subject, account_id) SELECT * FROM kept WHERE account_id IN (SELECT id FROM account)'
    echo 'ON CONFLICT DO NOTHING;'
    # 심사용 계정(ReviewLogin.java)은 연결된 로그인이 없어 목록에 없다. 지우지 않는다.
    echo "WITH gone AS (DELETE FROM account WHERE id NOT IN (SELECT account_id FROM kept) AND id <> '5e71e700-0000-4000-8000-000000000001' RETURNING 1)"
    echo "SELECT '지금 DB에 없어 지운 계정: ' || count(*) FROM gone;"
  } | sql -At -d tieout_restore
fi
# 백업한 뒤에 해제한 운영자가 되살아나지 않게 지정을 모두 지운다. operator.sh로 다시 지정한다.
has_operators() {
  [ "$(sql -At -d "$1" -c "SELECT to_regclass('operator_log') IS NOT NULL" < /dev/null)" = t ]
}
if has_operators tieout_restore; then
  sql -d tieout_restore -c 'DELETE FROM operator' < /dev/null
  echo "운영자 지정을 지웠다. operator.sh로 다시 지정한다."
  if [ "${2:-}" != all ] && has_operators tieout; then
    # 운영 기록은 지금 것이 백업보다 길다.
    sql -d tieout -c 'COPY operator_log TO STDOUT' < /dev/null > "$log"
    {
      echo 'BEGIN; DELETE FROM operator_log;'
      echo 'COPY operator_log FROM STDIN;'
      cat "$log"
      echo '\.'
      echo "SELECT setval(pg_get_serial_sequence('operator_log', 'id'), coalesce(max(id), 1)) FROM operator_log; COMMIT;"
    } | sql -At -d tieout_restore > /dev/null
  fi
fi
# 로그아웃한 세션과 끊은 앱 연결도 되살리지 않는다. 이용자는 다시 로그인한다.
sql -d tieout_restore -c 'DELETE FROM spring_session' -c 'DELETE FROM oauth2_authorization' < /dev/null
sql <<'SQL'
DROP DATABASE tieout WITH (FORCE);
ALTER DATABASE tieout_restore RENAME TO tieout;
SQL
echo "되돌림 끝: $1"
