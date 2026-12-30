import re
from pathlib import Path

import pytest
import yaml

from tests.xbrl_builder import ROOT
from worker.normalize.taxonomy import REFERENCE_VERSION, TaxonomyError, load_taxonomies
from worker.verifier.reconciliation_table import COMPONENTS_AXIS, NEW_MEMBER, OLD_MEMBER
from worker.verifier.standard import OPERATING_PROFIT

VALID: dict[str, object] = {
    "version": "2019-10-01",
    "source": {
        "document": "금융감독원 DART 택사노미 2019-10-01",
        "clause": "요소 정의",
        "url": "https://dart.fss.or.kr/Resource/Taxonomy/ifrs/2019-10-01/dart_2019-10-01.xsd",
    },
    "namespaces": {"http://dart.fss.or.kr/taxonomy/2019-10-01/ifrs/dart": "dart"},
    "renamed": {"dart_OtherCurrentAssets": "ifrs-full_OtherCurrentAssets"},
    "not_in_reference": [],
    "definition_differs": [],
}


def _write(root: Path, name: str, content: dict[str, object]) -> None:
    (root / "taxonomies").mkdir(exist_ok=True)
    (root / "taxonomies" / name).write_text(yaml.safe_dump(content, allow_unicode=True))


def test_loads_by_version(tmp_path: Path) -> None:
    _write(tmp_path, "a.yaml", VALID)
    (taxonomy,) = load_taxonomies(tmp_path)
    assert taxonomy.version == "2019-10-01"


def test_rejects_a_mapping_without_a_source(tmp_path: Path) -> None:
    _write(tmp_path, "a.yaml", {k: v for k, v in VALID.items() if k != "source"})
    with pytest.raises(TaxonomyError, match="source"):
        load_taxonomies(tmp_path)


def test_rejects_two_names_for_one_standard_name(tmp_path: Path) -> None:
    renamed = {"dart_A": "ifrs-full_X", "dart_B": "ifrs-full_X"}
    _write(tmp_path, "a.yaml", {**VALID, "renamed": renamed})
    with pytest.raises(TaxonomyError, match="ifrs-full_X"):
        load_taxonomies(tmp_path)


def test_rejects_a_repeated_version(tmp_path: Path) -> None:
    _write(tmp_path, "a.yaml", VALID)
    _write(tmp_path, "b.yaml", VALID)
    with pytest.raises(TaxonomyError, match="겹친다"):
        load_taxonomies(tmp_path)


def test_repository_mappings_load() -> None:
    taxonomies = {t.version: t for t in load_taxonomies(ROOT)}
    assert {"2013-03-31", "2019-10-01", "2022-12-01", "2026-01-31"} <= taxonomies.keys()
    reference = taxonomies[REFERENCE_VERSION]
    assert (reference.renamed, reference.not_in_reference) == ({}, frozenset())
    assert reference.definition_differs == frozenset()
    old = taxonomies["2019-10-01"]
    assert old.renamed["dart_OtherCurrentAssets"] == "ifrs-full_OtherCurrentAssets"


def test_december_2026_mapping_only_adds_items() -> None:
    taxonomies = {t.version: t for t in load_taxonomies(ROOT)}
    new, before = taxonomies["2026-12-01"], taxonomies["2026-01-31"]
    assert new.namespaces["http://dart.fss.or.kr/taxonomy/2026-12-01/ifrs/dart"] == "dart"
    assert (new.renamed, new.definition_differs) == (before.renamed, before.definition_differs)
    added = new.not_in_reference - before.not_in_reference
    assert before.not_in_reference <= new.not_in_reference
    assert len(added) == 8
    assert "dart_OfficiallyAssessedLandPriceWhenEntityAppliesCostModel" in added


def test_items_split_by_the_new_standard_are_not_linked() -> None:
    new = {t.version: t for t in load_taxonomies(ROOT)}["2027-01-31"]
    assert new.namespaces["http://dart.fss.or.kr/taxonomy/2027-01-31/ifrs/dart"] == "dart"
    # 환산이익은 영업, 투자, 재무로 나뉘었고 옛 이름은 영업 몫만 뜻한다.
    assert "dart_GainOnForeignExchangeTranslations" in new.definition_differs
    assert "dart_GainOnForeignExchangeTranslationsInvesting" in new.not_in_reference
    assert "ifrs-full_Revenue" not in new.definition_differs | new.not_in_reference


def test_new_items_used_by_the_rules_are_usable() -> None:
    new = {t.version: t for t in load_taxonomies(ROOT)}["2027-01-31"]
    used = {OPERATING_PROFIT, COMPONENTS_AXIS, NEW_MEMBER, OLD_MEMBER}
    assert new.added == used
    assert not used & new.not_in_reference


def test_concepts_named_by_the_rules_are_usable_in_the_new_version() -> None:
    new = {t.version: t for t in load_taxonomies(ROOT)}["2027-01-31"]
    unusable = new.definition_differs | new.not_in_reference
    texts = [path.read_text(encoding="utf-8") for path in (ROOT / "rules").glob("*.yaml")]
    named = {name for text in texts for name in re.findall(r"(?:ifrs-full|dart)_\w+", text)}
    assert named
    assert not named & unusable
