import json

from worker.harness.pipeline import ROOT
from worker.service.catalog import to_catalog
from worker.verifier.rule import load_rules


def test_every_rule_is_listed_with_its_source_and_highest_verdict() -> None:
    rules = {rule["id"]: rule for rule in json.loads(json.dumps(to_catalog(load_rules(ROOT))))}
    assert len(rules) == len(list((ROOT / "rules").glob("*.yaml")))
    assert all(rule["source"]["url"].startswith("https://") for rule in rules.values())
    highest = {name: rules[name]["highest"] for name in rules}
    assert highest["xbrl-calculation-linkbase"] == "오류"
    assert rules["xbrl-calculation-linkbase"]["confirmedThrough"] == 2025
    assert rules["xbrl-calculation-linkbase"]["confirmedReports"] == ["사업보고서"]
    assert rules["note-amount"]["confirmedThrough"] is None
    # 기준서가 차이를 허용한다(제1007호 문단 45).
    assert highest["closing-cash-balance"] == "불일치 가능성"
    assert highest["note-amount"] == "불일치 가능성"
    assert highest["opening-cash-balance"] == "검토 필요"
