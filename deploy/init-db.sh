#!/bin/sh
# 처음 만들 때 한 번 돈다. 백엔드는 자기 DB만, 워커는 마이그레이션이 준 표만 쓴다.
set -eu
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" \
  -v api="$TIEOUT_DB_PASSWORD" -v worker="$TIEOUT_WORKER_DB_PASSWORD" <<'SQL'
CREATE ROLE tieout LOGIN PASSWORD :'api';
CREATE ROLE tieout_worker LOGIN PASSWORD :'worker';
CREATE DATABASE tieout OWNER tieout;
REVOKE ALL ON DATABASE tieout FROM PUBLIC;
GRANT CONNECT ON DATABASE tieout TO tieout_worker;
SQL
