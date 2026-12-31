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
    # 확인한 사업연도 모두에서 오탐이 나와 "오류"를 낼 수 있는 해가 없다.
    assert highest["audited-statement-amount"] == "불일치 가능성"
    assert highest["note-amount"] == "불일치 가능성"
    assert highest["opening-cash-balance"] == "검토 필요"
    # 제1118호의 규칙은 실제 공시로 오탐을 확인하기 전까지 "오류"를 내지 않는다.
    assert highest["equity-component-balance-1118"] == "불일치 가능성"


def test_years_of_a_standard_are_shown_by_fiscal_year() -> None:
    rules = {rule["id"]: rule for rule in to_catalog(load_rules(ROOT))}
    old, new = rules["equity-component-balance"], rules["equity-component-balance-1118"]
    assert (old["validFrom"], old["validTo"]) == ("2011-01-01", "2026-12-31")
    assert (new["validFrom"], new["validTo"]) == ("2027-01-01", None)
    assert (old["standard"], new["standard"]) == ("제1001호", "제1118호")
    assert rules["closing-cash-balance"]["standard"] is None
    assert rules["closing-cash-balance"]["validTo"] is None
