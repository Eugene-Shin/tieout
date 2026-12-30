"""taxonomies/ 의 매핑표를 읽는다. 출처가 없는 매핑표는 로드하지 않는다."""

from collections import Counter
from pathlib import Path
from typing import Annotated, Self

import yaml
from pydantic import BaseModel, ConfigDict, HttpUrl, StringConstraints, model_validator

NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

# 표준 이름은 이 버전의 항목 이름이다. 규칙이 쓰는 이름도 이 버전을 따른다.
REFERENCE_VERSION = "2024-06-30"


class TaxonomyError(ValueError):
    """매핑표가 편입 조건을 지키지 않았다."""


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class TaxonomySource(_Strict):
    document: NonEmpty
    clause: NonEmpty
    url: HttpUrl


class Taxonomy(_Strict):
    """DART 택사노미 한 버전과 기준 버전의 차이. 여기 없는 항목은 이름과 정의가 같다."""

    version: NonEmpty
    source: TaxonomySource
    # 이름공간 → 항목 이름에 붙일 표준 접두어.
    namespaces: dict[NonEmpty, NonEmpty]
    renamed: dict[NonEmpty, NonEmpty]
    not_in_reference: frozenset[NonEmpty]
    definition_differs: frozenset[NonEmpty]
    # 기준 버전에는 없지만 규칙이 찾는 항목이라 공시에 적힌 이름을 그대로 쓴다.
    added: frozenset[NonEmpty] = frozenset()

    @model_validator(mode="after")
    def _is_one_to_one(self) -> Self:
        repeated = [name for name, count in Counter(self.renamed.values()).items() if count > 1]
        if repeated:
            raise ValueError(f"여러 항목이 한 표준 이름으로 묶인다: {repeated}")
        return self


def load_taxonomies(root: Path) -> tuple[Taxonomy, ...]:
    taxonomies = tuple(_load(path) for path in sorted((root / "taxonomies").glob("*.yaml")))
    versions = [taxonomy.version for taxonomy in taxonomies]
    if len(versions) != len(set(versions)):
        raise TaxonomyError("택사노미 버전이 겹친다")
    return taxonomies


def _load(path: Path) -> Taxonomy:
    try:
        return Taxonomy.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (yaml.YAMLError, ValueError) as error:
        raise TaxonomyError(f"{path.name}: {error}") from error
