#!/bin/sh
# 운영 화면을 쓸 계정을 정한다: sh infra/server/operator.sh grant|revoke|list [계정 번호]
# 계정 번호는 계정 화면에 보이는 여덟 자리다.
set -eu
umask 077
cd "${TIEOUT_HOME:-/opt/tieout}/current"
# shellcheck source=infra/server/lib.sh
. infra/server/lib.sh
export TIEOUT_BUCKET
TIEOUT_BUCKET=$(sed -n 's/^TIEOUT_BUCKET=//p' "$HOME_DIR/.env")

sql() {
  compose exec -T db psql -qAt -v ON_ERROR_STOP=1 -v number="${number:-}" -h 127.0.0.1 -U postgres -d tieout
}

action=${1:-}
number=${2:-}
case "$action" in
  list)
    echo "SELECT left(account_id::text, 8), granted_at FROM operator ORDER BY granted_at" | sql
    exit 0
    ;;
  grant)
    log=GRANT
    change="INSERT INTO operator (account_id) SELECT id FROM found ON CONFLICT DO NOTHING RETURNING account_id"
    ;;
  revoke)
    log=REVOKE
    change="DELETE FROM operator WHERE account_id IN (SELECT id FROM found) RETURNING account_id"
    ;;
  *) echo "grant, revoke, list 가운데 하나를 적는다." >&2; exit 1 ;;
esac
printf '%s\n' "$number" | grep -qxE '[0-9a-f]{8}' || { echo "계정 번호는 여덟 자리다." >&2; exit 1; }
# 앞 여덟 자리가 같은 계정이 둘이면 아무것도 하지 않는다.
done=$(sql <<SQL
WITH matched AS (SELECT id FROM account WHERE left(id::text, 8) = :'number'),
     found AS (SELECT id FROM matched WHERE (SELECT count(*) FROM matched) = 1),
     changed AS ($change)
INSERT INTO operator_log (action, target) SELECT '$log', account_id FROM changed RETURNING action;
SQL
)
[ -n "$done" ] || { echo "바뀐 것이 없다. 계정 번호와 지금 목록(list)을 확인한다." >&2; exit 1; }
echo "$log $number"
