"""마감 시각에 멈춘 학습을 다른 컴퓨터로 옮길 묶음을 만들고, 옮긴 곳에서 확인한다.

학습을 한 컴퓨터에서 시작하고 다른 GPU 컴퓨터에서 이어 갈 때 쓴다.
옮긴 곳에서는 새 zip(코드)을 먼저 풀고, 그 위에 이 묶음을 풀고, `bash run.sh go`를 실행한다.
끝난 단계는 건너뛰고 GRPO는 마지막 체크포인트(어댑터, 최적화 상태, 단계, 난수 상태)부터 잇는다.

    python3 -m training.carry pack ~/tieout-pilot carry.zip
    python3 -m training.carry verify ~/tieout-pilot

모델, 설치 파일, 캐시는 넣지 않는다(옮긴 곳에서 다시 받는다). 설치, 모델 받기, GPU 점검 단계는
옮긴 컴퓨터에서 다시 해야 해서 끝난 표시를 넣지 않는다. 기록의 사용자 폴더 이름은 "~"로 바꾸고,
키처럼 보이는 글자가 있으면 묶지 않는다.

표준 라이브러리만 쓴다.
"""

import argparse
import hashlib
import os
import re
import sys
import zipfile
from collections.abc import Iterator, Sequence
from pathlib import Path

INCLUDE = ("data/training", "result")
# 옮긴 컴퓨터에서 다시 해야 하는 단계.
REDO = ("install", "download-26b", "download-fast", "gpu-check")
MANIFEST = "carry-manifest.tsv"
TEXT = {".log", ".txt", ".json", ".jsonl", ".yaml", ".md", ".csv", ".tsv", ".args"}
# 키처럼 보이는 글자. OpenDART 키는 요청 주소에 crtfc_key로 들어간다. 16진수 40자만으로는 찾지
# 않는다(모델 저장 폴더 이름의 커밋 해시와 겹친다).
SECRET = re.compile(
    rb"crtfc_key=|(?:OPENDART|OPENROUTER|ANTHROPIC|HF)_(?:API_)?(?:KEY|TOKEN)\s*=\s*[^\s$]"
    rb"|\bhf_[A-Za-z0-9]{30,}|\bsk-(?:or|ant)-[A-Za-z0-9_-]{10,}"
)


def stop(message: str) -> None:
    print(message, file=sys.stderr)
    raise SystemExit(1)


def chosen(root: Path) -> Iterator[tuple[str, Path]]:
    for top in INCLUDE:
        folder = root / top
        if folder.is_dir():
            for path in sorted(folder.rglob("*")):
                if path.is_file() and not path.is_symlink():
                    yield path.relative_to(root).as_posix(), path
    for path in sorted((root / "state").glob("*")):
        redo = path.suffix == ".done" and path.stem in REDO
        if path.is_file() and path.suffix in {".done", ".yaml"} and not redo:
            yield path.relative_to(root).as_posix(), path


def content(path: Path) -> bytes:
    data = path.read_bytes()
    if path.suffix in TEXT:
        data = data.replace(str(Path.home()).encode(), b"~")
    return data


def secrets(name: str, data: bytes) -> bool:
    return Path(name).suffix in TEXT and SECRET.search(data) is not None


def pack(root: Path, archive: Path) -> int:
    if (root / "state/lock").exists() and _locked(root / "state/lock"):
        stop("학습이 아직 실행 중입니다. 멈춘 뒤에 묶어 주세요.")
    rows, found = [], []
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as out:
        for name, path in chosen(root):
            data = content(path)
            if secrets(name, data):
                found.append(name)
                continue
            out.writestr(name, data)
            rows.append(f"{name}\t{len(data)}\t{hashlib.sha256(data).hexdigest()}\n")
        out.writestr(MANIFEST, "".join(rows))
    if found:
        archive.unlink()
        stop("키처럼 보이는 글자가 있어 묶지 않았습니다: " + ", ".join(found))
    total = sum(int(row.split("\t")[1]) for row in rows)
    print(f"{archive}: 파일 {len(rows)}개, 풀었을 때 {total / 1024**3:.2f}GB")
    for line in checkpoints(root):
        print(line)
    return 0


def _locked(lock: Path) -> bool:
    import fcntl

    with lock.open("a") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(file, fcntl.LOCK_UN)
    return False


def checkpoints(root: Path) -> list[str]:
    lines = []
    for run in sorted((root / "data/training/runs").glob("*")):
        steps = sorted(int(p.name.split("-")[1]) for p in run.glob("checkpoint-*") if p.is_dir())
        if steps:
            lines.append(f"{run.name}: 마지막 체크포인트 {steps[-1]}단계")
    return lines


def verify(root: Path) -> int:
    manifest = root / MANIFEST
    if not manifest.is_file():
        stop(f"{manifest} 이 없습니다. carry.zip을 이 폴더에 풀었는지 확인해 주세요.")
    bad = []
    for line in manifest.read_text(encoding="utf-8").splitlines():
        name, _size, digest = line.split("\t")
        path = root / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            bad.append(name)
    if bad:
        stop(f"옮긴 파일 {len(bad)}개가 다릅니다: " + ", ".join(bad[:10]))
    print("옮긴 파일이 모두 같습니다.")
    for line in checkpoints(root):
        print(line)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("pack", "verify"))
    parser.add_argument("root", type=Path)
    parser.add_argument("archive", type=Path, nargs="?")
    args = parser.parse_args(argv)
    root = Path(os.path.abspath(args.root))
    if args.action == "pack":
        if args.archive is None:
            stop("묶음 파일 이름을 주세요.")
        archive = args.archive if args.archive.is_absolute() else root / args.archive
        return pack(root, archive)
    return verify(root)


if __name__ == "__main__":
    sys.exit(main())
