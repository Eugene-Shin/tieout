#!/bin/bash
# GPU 컴퓨터로 옮길 압축 파일을 만든다. 저장소의 코드와 연습 문제만 담는다.
# 사용법: bash training/local/pack.sh 만들-파일.zip
set -euo pipefail
OUT=$(realpath -m "$1")
cd "$(dirname "$0")/../.."
FOLDER=$(mktemp -d)
trap 'rm -rf "$FOLDER"' EXIT
git archive HEAD pyproject.toml uv.lock rules taxonomies tests/fixtures worker training | tar -x --warning=no-timestamp -C "$FOLDER"
cp training/local/run.sh "$FOLDER/run.sh"
for set in data/training/*/train.jsonl; do
  folder=$(dirname "$set")
  mkdir -p "$FOLDER/$folder"
  cp "$folder"/{train,eval}.jsonl "$FOLDER/$folder/"
done
rm -f "$OUT"
(cd "$FOLDER" && python3 -m zipfile -c "$OUT" ./*)
