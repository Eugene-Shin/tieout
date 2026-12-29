import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).parents[2] / "infra" / "server" / "blocked.py"
# 네덜란드의 이웃한 두 덩이, 한국, 미국, 영국.
ROWS = "2.0.0.0/25,NL\n2.0.0.128/25,NL\n1.11.0.0/16,KR\n3.0.0.0/8,US\n5.0.0.0/16,GB\n"


def run(source: str, target: Path, least: int = 2) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        [sys.executable, "-I", str(SCRIPT), str(target), str(least)],
        input=source,
        capture_output=True,
        text=True,
        check=False,
    )


def test_blocked_ranges_are_merged(tmp_path: Path) -> None:
    target = tmp_path / "ranges.caddy"

    assert run(ROWS, target).returncode == 0

    lines = target.read_text().splitlines()
    assert lines == ["@blocked {", "\tremote_ip 2.0.0.0/24", "\tremote_ip 5.0.0.0/16", "}"]


def test_short_list_keeps_the_old_one(tmp_path: Path) -> None:
    target = tmp_path / "ranges.caddy"
    target.write_text("old")

    assert run(ROWS, target, least=3).returncode != 0

    assert target.read_text() == "old"


def test_strange_line_keeps_the_old_one(tmp_path: Path) -> None:
    target = tmp_path / "ranges.caddy"
    target.write_text("old")

    assert run(ROWS + "0.0.0.0/0 }\nrespond hi,NL\n", target).returncode != 0

    assert target.read_text() == "old"
