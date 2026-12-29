"""학습 코드가 가져오는 외부 이름이 설치된 패키지에 없으면 긴 단계 전에 알린다."""

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from training import preflight


@pytest.fixture
def package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path / "site"
    (root / "fakepkg/sub").mkdir(parents=True)
    (root / "fakepkg/__init__.py").write_text("here = 1\n", encoding="utf-8")
    (root / "fakepkg/sub/__init__.py").write_text("", encoding="utf-8")
    (root / "fakepkg/sub/child.py").write_text("", encoding="utf-8")
    monkeypatch.syspath_prepend(str(root))
    monkeypatch.setattr(preflight, "PACKAGES", frozenset({"fakepkg"}))
    yield tmp_path / "code"
    for name in [n for n in sys.modules if n.startswith("fakepkg")]:
        del sys.modules[name]


def write(folder: Path, text: str) -> None:
    folder.mkdir(exist_ok=True)
    (folder / "module.py").write_text(text, encoding="utf-8")


def test_names_inside_functions_are_checked(package: Path) -> None:
    write(package, "def start():\n    from fakepkg import gone\n")
    assert preflight.missing(package) == [
        f"{package / 'module.py'}:2 fakepkg.gone: "
        "ModuleNotFoundError: No module named 'fakepkg.gone'"
    ]


def test_names_and_submodules_that_exist_pass(package: Path) -> None:
    write(
        package,
        "import fakepkg.sub\nfrom fakepkg import here\nfrom fakepkg.sub import child\n"
        "from . import local\nimport json\nfrom pathlib import Path\n",
    )
    assert preflight.missing(package) == []


def test_a_missing_module_is_reported(package: Path) -> None:
    write(package, "import fakepkg.nothing\n")
    assert preflight.missing(package)[0].endswith(
        "fakepkg.nothing: ModuleNotFoundError: No module named 'fakepkg.nothing'"
    )


def test_main_exits_with_failure_only_when_something_is_missing(
    package: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(package, "from fakepkg import here\n")
    assert preflight.main([str(package)]) == 0
    assert "모두 있음" in capsys.readouterr().out
    write(package, "from fakepkg import gone\n")
    assert preflight.main([str(package)]) == 1
    assert "실패" in capsys.readouterr().out


def test_the_training_code_reads_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Path] = []

    def record(folder: Path) -> list[str]:
        seen.append(folder)
        return []

    monkeypatch.setattr(preflight, "missing", record)
    assert preflight.main([]) == 0
    assert seen == [Path("training")]
