from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.xbrl_builder import ROOT
from worker.verifier.rule import RuleError, Standard, load_rules


@pytest.fixture
def document() -> dict[str, Any]:
    text = (ROOT / "rules" / "xbrl-calculation-linkbase.yaml").read_text(encoding="utf-8")
    loaded: dict[str, Any] = yaml.safe_load(text)
    return loaded


def _write(root: Path, document: dict[str, Any], name: str = "r.yaml") -> Path:
    (root / "rules").mkdir(exist_ok=True)
    for path in document.get("tests", {}).values():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text("{}")
    (root / "rules" / name).write_text(yaml.safe_dump(document, allow_unicode=True))
    return root


def test_repository_rules_load() -> None:
    assert load_rules(ROOT)


@pytest.mark.parametrize("field", ["source", "tests", "tolerance", "tier"])
def test_rejects_rules_without_required_fields(
    tmp_path: Path, document: dict[str, Any], field: str
) -> None:
    del document[field]
    with pytest.raises(RuleError, match=field):
        load_rules(_write(tmp_path, document))


def test_rejects_empty_clause(tmp_path: Path, document: dict[str, Any]) -> None:
    document["source"]["clause"] = " "
    with pytest.raises(RuleError, match="clause"):
        load_rules(_write(tmp_path, document))


def test_rejects_missing_test_file(tmp_path: Path, document: dict[str, Any]) -> None:
    _write(tmp_path, document)
    (tmp_path / document["tests"]["violation"]).unlink()
    with pytest.raises(RuleError, match="테스트 사례"):
        load_rules(tmp_path)


def test_rejects_duplicate_ids(tmp_path: Path, document: dict[str, Any]) -> None:
    _write(tmp_path, document, "a.yaml")
    with pytest.raises(RuleError, match="겹친다"):
        load_rules(_write(tmp_path, document, "b.yaml"))


@pytest.mark.parametrize("tier", ["A", "B"])
@pytest.mark.parametrize("field", ["confirmed_through", "confirmed_reports"])
def test_confirming_tiers_say_where_they_were_checked(
    tmp_path: Path, document: dict[str, Any], tier: str, field: str
) -> None:
    document["tier"] = tier
    del document[field]
    with pytest.raises(RuleError, match=field):
        load_rules(_write(tmp_path, document))


def test_unconfirmed_years_are_ordered(tmp_path: Path, document: dict[str, Any]) -> None:
    document["unconfirmed_years"] = [{"first": 2024, "last": 2023}]
    with pytest.raises(RuleError, match="last"):
        load_rules(_write(tmp_path, document))


def test_validity_period(tmp_path: Path, document: dict[str, Any]) -> None:
    document.update(valid_from=date(2025, 1, 1), valid_to=date(2025, 12, 31))
    (rule,) = load_rules(_write(tmp_path, document))
    assert rule.is_valid_on(date(2025, 12, 31))
    assert not rule.is_valid_on(date(2026, 1, 1))
    assert not rule.is_valid_on(date(2024, 12, 31))

    document["valid_to"] = date(2024, 1, 1)
    with pytest.raises(RuleError, match="valid_to"):
        load_rules(_write(tmp_path, document))


def test_last_start_needs_a_standard(tmp_path: Path, document: dict[str, Any]) -> None:
    document["last_start"] = date(2029, 12, 31)
    with pytest.raises(RuleError, match="last_start"):
        load_rules(_write(tmp_path, document))
    document["standard"] = "제1118호"
    (rule,) = load_rules(_write(tmp_path, document))
    assert rule.standard is Standard.KIFRS_1118


@pytest.mark.parametrize(
    ("check", "links"),
    [("cross_statement", []), ("calculation_linkbase", None)],
)
def test_links_belong_only_to_cross_statement_rules(
    tmp_path: Path, document: dict[str, Any], check: str, links: list[Any] | None
) -> None:
    link = {
        "name": "기말",
        "left": {"statement": "현금흐름표", "concept": "a"},
        "right": {"statement": "재무상태표", "concept": "b"},
    }
    document["check"] = check
    document["links"] = [link] if links is None else links
    with pytest.raises(RuleError, match="links"):
        load_rules(_write(tmp_path, document))
