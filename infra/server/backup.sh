#!/bin/sh
# 지금 도는 버전의 DB를 백업한다: sh infra/server/backup.sh
set -eu
umask 077
cd "${TIEOUT_HOME:-/opt/tieout}/current"
# shellcheck source=infra/server/lib.sh
. infra/server/lib.sh
export TIEOUT_BUCKET
TIEOUT_BUCKET=$(sed -n 's/^TIEOUT_BUCKET=//p' "$HOME_DIR/.env")
backup daily
