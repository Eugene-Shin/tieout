"""학습이 모두 끝난 뒤 남길 것을 압축 파일 하나로 모으고, 확인한 뒤에만 두 폴더를 지운다.

학습이 끝난 뒤 우분투 폴더와 윈도우 폴더의 산출물 중 필요한 것을 하나로 압축하고,
원본과 대조한 다음 우리가 만든 파일만 지운다.
설치한 패키지가 없어도 돌도록 표준 라이브러리만 쓴다. ~/tieout-pilot 에서:

  1. 모으기:  python3 -m training.cleanup collect ~/tieout-pilot /mnt/c/tieout-pilot \
                 --to ~/tieout-final.zip
     압축 파일을 다시 열어 원본과 하나하나 비교한다.
  2. 압축 파일을 안전한 곳으로 옮기거나 올린다.
  3. 지우기:  python3 -m training.cleanup delete ~/tieout-pilot /mnt/c/tieout-pilot \
                 --archive 옮긴곳.zip
     압축 파일을 원본과 다시 비교하고, 폴더와 크기를 보여 준 뒤 "지우기"를 입력해야 지운다.

남기는 것: 마지막·최고 어댑터, 설정, 계획, 평가 결과, 모델 답 원본, 기록, 패키지 버전,
쓴 문제의 해시, 우리가 만들지 않은 파일.
빼는 것: 기본 모델, 가상 환경, 캐시, 다시 받을 수 있는 실행 파일.
이어 하기 체크포인트는 크기만 보여 주고 빼며, --with-checkpoints로 넣는다.
지우는 것은 두 폴더 안에서 우리가 만든 것뿐이다. 우리가 만들지 않은 파일은 압축 파일에 넣고
그대로 둔다.
"""

import argparse
import fcntl
import hashlib
import io
import os
import shutil
import sys
import zipfile
from collections.abc import Iterator, Sequence
from pathlib import Path

NAME = "tieout-pilot"
ANSWER = "지우기"
# 압축 파일 안에 그대로 가져가는 것(우분투 폴더 기준).
KEEP = ("data/training/runs", "result", "training/configs", "uv.lock", "pyproject.toml", "run.sh")
# 압축 파일에서 빼는 것. 다시 받거나 다시 설치할 수 있다.
SKIP = ("cache", ".venv", "tools")
# 우분투 폴더에서 우리가 만든 것. 이것만 지운다.
OURS = (
    *("pyproject.toml", "uv.lock", "run.sh", "result.zip", "PAUSE"),
    *("rules", "taxonomies", "tests", "training", "worker", "data/training"),
    *("state", "result", *SKIP),
)
# run.sh가 단계가 아니면서 result/에 남기는 기록.
NOT_STAGES = {"preflight"}
TEXT = {".log", ".txt", ".json", ".jsonl", ".md", ".yaml", ".yml", ".csv", ".tsv", ".args"}


def stop(message: str) -> None:
    raise SystemExit(message)


def size(byte_count: int) -> str:
    amount = float(byte_count)
    for unit in ("B", "KB", "MB", "GB"):
        if amount < 1024 or unit == "GB":
            return f"{amount:.1f}{unit}" if unit != "B" else f"{byte_count}B"
        amount /= 1024
    return f"{amount:.1f}TB"  # pragma: no cover


def files(folder: Path) -> Iterator[Path]:
    """링크는 따라가지 않는다."""
    for top, dirs, names in os.walk(folder):
        dirs.sort()
        for name in sorted(names):
            path = Path(top, name)
            if not path.is_symlink():
                yield path


def folder_size(folder: Path) -> int:
    return sum(p.stat().st_size for p in files(folder)) if folder.is_dir() else 0


def under(relative: str, prefixes: Sequence[str]) -> bool:
    return any(relative == p or relative.startswith(p + "/") for p in prefixes)


def checked(path_text: str, archive: Path | None = None) -> Path:
    """지울 수 있는 폴더인지 본다. 빈 경로, 링크, 이름이 다른 폴더는 거절한다."""
    if not path_text.strip():
        stop("폴더 경로가 비어 있습니다.")
    path = Path(path_text).expanduser()
    if path.is_symlink():
        stop(f"{path} 는 다른 곳을 가리키는 링크입니다. 실제 폴더 경로를 주세요.")
    path = Path(os.path.abspath(path))
    if path.name != NAME or not path.is_dir():
        stop(f"{path} 는 {NAME} 폴더가 아닙니다.")
    for link in (Path(top, n) for top, ds, fs in os.walk(path) for n in ds + fs):
        if not link.is_symlink() or under(link.relative_to(path).as_posix(), SKIP):
            continue
        if not link.resolve().is_relative_to(path):
            stop(f"{link} 는 폴더 밖을 가리키는 링크입니다. 손대지 않고 멈춥니다.")
    if archive is not None and Path(os.path.abspath(archive)).is_relative_to(path):
        stop(f"압축 파일은 {path} 밖에 두어야 합니다.")
    return path


def not_running(ubuntu: Path) -> None:
    lock = ubuntu / "state/lock"
    if not lock.exists():
        return
    with lock.open("a") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            stop("학습이 실행 중입니다. 끝난 뒤 다시 실행해 주세요.")


def unfinished(ubuntu: Path) -> list[str]:
    """시작했지만 끝나지 않은 단계."""
    logs = sorted((ubuntu / "result").glob("*.log"))
    names = [log.stem for log in logs if log.stem not in NOT_STAGES]
    return [name for name in names if not (ubuntu / "state" / f"{name}.done").exists()]


def ours_in_windows(relative: str) -> bool:
    return relative == "result.zip" or (
        relative.startswith("tieout-") and relative.endswith(".zip")
    )


def plan(ubuntu: Path, windows: Path, checkpoints: bool) -> dict[str, Path]:
    """압축 파일 안 이름 → 원본."""
    chosen: dict[str, Path] = {}
    for path in files(ubuntu):
        relative = path.relative_to(ubuntu).as_posix()
        kept = under(relative, KEEP) or (relative.startswith("state/") and path.suffix == ".yaml")
        resume = "/checkpoint-" in f"/{relative}"
        if not under(relative, OURS) or (kept and (checkpoints or not resume)):
            chosen[f"ubuntu/{relative}"] = path
    for path in files(windows):
        relative = path.relative_to(windows).as_posix()
        if not ours_in_windows(relative):
            chosen[f"windows/{relative}"] = path
    return chosen


def content(path: Path) -> bytes:
    """압축 파일에 넣을 내용. 글 파일에서는 사용자 폴더 이름을 ~로 바꾼다."""
    data = path.read_bytes()
    if path.suffix in TEXT:
        data = data.replace(str(Path.home()).encode(), b"~")
    return data


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def packages(ubuntu: Path) -> str:
    rows = []
    for info in sorted(ubuntu.glob(".venv/lib/python*/site-packages/*.dist-info")):
        name, _, version = info.name.removesuffix(".dist-info").rpartition("-")
        rows.append(f"{name} {version}")
    return "\n".join(rows) + "\n"


def problems(ubuntu: Path) -> str:
    rows = []
    for path in sorted(ubuntu.glob("data/training/*/*.jsonl")):
        rows.append(f"{sha256_file(path)}  {path.relative_to(ubuntu).as_posix()}")
    return "\n".join(rows) + "\n"


def listing(folder: Path, keep: bool = False) -> str:
    rows = ["경로\t크기\tsha256"]
    for path in files(folder):
        relative = path.relative_to(folder).as_posix()
        if keep or ours_in_windows(relative):
            rows.append(f"{relative}\t{path.stat().st_size}\t{sha256_file(path)}")
    return "\n".join(rows) + "\n"


def checkpoints(ubuntu: Path) -> list[tuple[Path, int]]:
    found = sorted((ubuntu / "data/training/runs").glob("*/checkpoint-*"))
    return [(path, folder_size(path)) for path in found if path.is_dir()]


def verify(archive: Path, chosen: dict[str, Path]) -> None:
    """압축 파일을 다시 열어 목록과 원본을 하나하나 비교한다."""
    with zipfile.ZipFile(archive) as opened:
        if opened.testzip() is not None:
            stop(f"{archive} 가 손상되었습니다.")
        rows = opened.read("MANIFEST.tsv").decode("utf-8").splitlines()[1:]
        expected = {name: digest for name, _, digest in (row.split("\t") for row in rows)}
        for name, digest in expected.items():
            if hashlib.sha256(opened.read(name)).hexdigest() != digest:
                stop(f"압축 파일 안의 {name} 가 목록과 다릅니다.")
    if set(expected) != set(chosen):
        stop("압축 파일의 목록이 지금 폴더와 다릅니다. 모으기를 다시 해 주세요.")
    for name, path in chosen.items():
        if hashlib.sha256(content(path)).hexdigest() != expected[name]:
            stop(
                f"{name} 가 압축 파일과 다릅니다. 모은 뒤에 바뀌었습니다. 모으기를 다시 해 주세요."
            )


def collect(ubuntu: Path, windows: Path, archive: Path, args: argparse.Namespace) -> int:
    not_running(ubuntu)
    left = unfinished(ubuntu)
    if left and not args.allow_unfinished:
        stop(
            f"끝나지 않은 단계가 있습니다: {', '.join(left)}. 이어서 끝내거나, 그대로 정리하려면 "
            "--allow-unfinished를 붙여 주세요."
        )
    for folder in (ubuntu, windows):
        print(f"{folder}: {size(folder_size(folder))}")
    found = checkpoints(ubuntu)
    if found:
        total = sum(n for _, n in found)
        print(f"이어 하기 체크포인트 {len(found)}개, {size(total)}:")
        for path, n in found:
            print(f"  {path.relative_to(ubuntu)}  {size(n)}")
        print(
            "  학습을 더 이어 갈 계획이 없으면 빼기를 권합니다. 마지막·최고 어댑터는 따로 남깁니다."
            + (" 이번에는 넣습니다." if args.with_checkpoints else " 이번에는 뺍니다.")
        )
    chosen = plan(ubuntu, windows, args.with_checkpoints)
    others = [
        name
        for name in chosen
        if name.startswith("windows/") or not under(name.removeprefix("ubuntu/"), OURS)
    ]
    archive.parent.mkdir(parents=True, exist_ok=True)
    manifest = io.StringIO()
    manifest.write("이름\t크기\tsha256\n")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as out:
        for name, path in chosen.items():
            data = content(path)
            out.writestr(name, data)
            manifest.write(f"{name}\t{len(data)}\t{hashlib.sha256(data).hexdigest()}\n")
        out.writestr("MANIFEST.tsv", manifest.getvalue())
        out.writestr("packages.txt", packages(ubuntu))
        out.writestr("problems-sha256.txt", problems(ubuntu))
        out.writestr("windows-files.tsv", listing(windows))
        out.writestr("not-ours.txt", "\n".join(others) + "\n")
    verify(archive, chosen)
    print(f"압축 파일: {archive} ({size(archive.stat().st_size)}, 파일 {len(chosen)}개)")
    print("확인 완료: 압축 파일을 다시 열어 원본과 모두 같음을 확인했습니다.")
    if others:
        print("우리가 만들지 않은 파일(압축 파일에 넣고, 지울 때도 남깁니다):")
        for name in others:
            print(f"  {name}")
    print("압축 파일을 안전한 곳으로 옮기거나 올린 뒤 delete로 지우세요.")
    return 0


def delete(ubuntu: Path, windows: Path, archive: Path, args: argparse.Namespace) -> int:
    not_running(ubuntu)
    if not archive.is_file():
        stop(f"압축 파일 {archive} 가 없습니다. 옮긴 곳을 --archive로 알려 주세요.")
    with zipfile.ZipFile(archive) as opened:
        names = set(opened.namelist())
    with_checkpoints = any("/checkpoint-" in name for name in names)
    verify(archive, plan(ubuntu, windows, with_checkpoints))
    print(f"압축 파일 {archive} 를 원본과 다시 비교했고 모두 같습니다.")
    targets = [ubuntu / item for item in OURS if (ubuntu / item).exists()]
    targets += [p for p in files(windows) if ours_in_windows(p.relative_to(windows).as_posix())]
    print("지울 것:")
    for folder in (ubuntu, windows):
        mine = [t for t in targets if t.is_relative_to(folder)]
        total = sum(folder_size(t) if t.is_dir() else t.stat().st_size for t in mine)
        print(f"  {folder} 안의 우리 파일 {size(total)}")
    answer = args.yes if args.yes is not None else input(f'지우려면 "{ANSWER}"를 입력하세요: ')
    if answer.strip() != ANSWER:
        print("지우지 않았습니다.")
        return 1
    for target in targets:
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        else:
            target.unlink()
    for folder in (ubuntu / "data", ubuntu, windows):
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
    print("지웠습니다. 남은 것(우리가 만들지 않은 파일)은 그대로 두었습니다.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["collect", "delete"])
    parser.add_argument("ubuntu")
    parser.add_argument("windows")
    parser.add_argument("--to", type=Path, help="모은 압축 파일을 둘 곳(두 폴더 밖)")
    parser.add_argument("--archive", type=Path, help="옮겨 둔 압축 파일")
    parser.add_argument("--with-checkpoints", action="store_true")
    parser.add_argument("--allow-unfinished", action="store_true")
    parser.add_argument("--yes", help=f'"{ANSWER}"를 미리 줄 때')
    args = parser.parse_args(argv)
    archive: Path | None = args.to if args.action == "collect" else args.archive
    if archive is None:
        stop("압축 파일 위치(--to 또는 --archive)를 주세요.")
    assert archive is not None  # noqa: S101
    ubuntu = checked(args.ubuntu, archive)
    windows = checked(args.windows, archive)
    if args.action == "collect":
        return collect(ubuntu, windows, Path(os.path.abspath(archive)), args)
    return delete(ubuntu, windows, Path(os.path.abspath(archive)), args)


if __name__ == "__main__":
    sys.exit(main())
