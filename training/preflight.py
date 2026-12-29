"""긴 단계 전에 학습 코드가 쓰는 외부 패키지 이름이 설치된 버전에 모두 있는지 본다.

GPU가 있어야 도는 함수 안의 import는 테스트에서 실행되지 않아, 패키지 버전이 바뀌면
GPU 단계를 시작한 뒤에야 실패한다(12-29 시험 학습). 여기서 미리 가져와 본다.

python -m training.preflight [폴더 ...]   # 기본은 training
"""

import ast
import importlib
import sys
from collections.abc import Iterator
from pathlib import Path

PACKAGES = frozenset(
    {
        "accelerate",
        "bitsandbytes",
        "datasets",
        "huggingface_hub",
        "peft",
        "safetensors",
        "tokenizers",
        "torch",
        "transformers",
        "trl",
        "vllm",
    }
)


def imports(folder: Path) -> Iterator[tuple[str, str, str | None]]:
    """(위치, 모듈, 이름). `import 모듈`이면 이름은 None."""
    for path in sorted(folder.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            where = f"{path}:{getattr(node, 'lineno', 0)}"
            if isinstance(node, ast.Import):
                for alias in node.names:
                    yield where, alias.name, None
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                for alias in node.names:
                    yield where, node.module, alias.name


def missing(folder: Path) -> list[str]:
    problems = []
    for where, module, name in imports(folder):
        if module.split(".")[0] not in PACKAGES:
            continue
        try:
            loaded = importlib.import_module(module)
            if name is not None and not hasattr(loaded, name):
                importlib.import_module(f"{module}.{name}")
        except Exception as error:
            label = module if name is None else f"{module}.{name}"
            problems.append(f"{where} {label}: {type(error).__name__}: {error}")
    return problems


def main(argv: list[str]) -> int:
    folders = [Path(a) for a in argv] or [Path("training")]
    problems = [p for folder in folders for p in missing(folder)]
    for problem in problems:
        print(problem)
    print("가져오기 확인: " + ("실패" if problems else "모두 있음"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
