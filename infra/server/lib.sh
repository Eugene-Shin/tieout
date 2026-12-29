# shellcheck shell=sh
# deploy.sh, backup.sh, restore.sh가 함께 쓴다. 풀어 둔 배포 파일의 맨 위에서 부른다.
HOME_DIR=${TIEOUT_HOME:-/opt/tieout}
PATH=$PATH:/snap/bin # aws

compose() {
  docker compose --env-file "$HOME_DIR/.env" -f compose.yaml -f infra/server/compose.yaml "$@"
}

# DB를 백업해 S3에 올린다. 올린 이름을 돌려준다. 부른 쪽의 변수를 건드리지 않게 괄호로 감싼다.
backup() (
  name="backups/$(date -u +%Y%m%dT%H%M%SZ)-$1.dump"
  file=$(mktemp)
  compose exec -T db pg_dump -h 127.0.0.1 -U postgres -Fc tieout < /dev/null > "$file" ||
    { rm -f "$file"; exit 1; }
  aws s3 cp --only-show-errors "$file" "s3://$TIEOUT_BUCKET/$name" || { rm -f "$file"; exit 1; }
  rm -f "$file"
  echo "$name"
)
