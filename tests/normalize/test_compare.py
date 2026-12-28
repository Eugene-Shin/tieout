from pathlib import Path

from worker.normalize.compare import Element, compare, read_elements, read_labels

MONEY = Element("monetaryItemType", "instant", "debit")
TEXT = Element("stringItemType", "duration", None)


def test_same_name_and_definition_needs_no_entry() -> None:
    result = compare({"dart_A": MONEY}, {}, {"dart_A": MONEY}, {})
    assert (result.renamed, result.not_in_reference, result.definition_differs) == ({}, [], [])


def test_changed_sign_or_period_is_not_the_same_item() -> None:
    credit = Element("monetaryItemType", "instant", "credit")
    assert compare({"dart_A": credit}, {}, {"dart_A": MONEY}, {}).definition_differs == ["dart_A"]


def test_text_types_are_compared_as_one_kind() -> None:
    block = Element("textBlockItemType", "duration", None)
    assert compare({"dart_A": TEXT}, {}, {"dart_A": block}, {}).definition_differs == []


def test_dart_item_replaced_by_the_ifrs_item() -> None:
    result = compare(
        {"dart_OtherNonCurrentAssets": MONEY},
        {"dart_OtherNonCurrentAssets": "Other non-current assets"},
        {"ifrs-full_OtherNoncurrentAssets": MONEY},
        {"ifrs-full_OtherNoncurrentAssets": "Other non-current assets"},
    )
    assert result.renamed == {"dart_OtherNonCurrentAssets": "ifrs-full_OtherNoncurrentAssets"}


def test_replacement_needs_the_same_label_and_definition() -> None:
    reference = {"ifrs-full_A": MONEY}
    labels = {"ifrs-full_A": "Assets"}
    for element, label in ((MONEY, {}), (MONEY, {"dart_A": "Other"}), (TEXT, {"dart_A": "Assets"})):
        result = compare({"dart_A": element}, label, reference, labels)
        assert (result.renamed, result.not_in_reference) == ({}, ["dart_A"])


def test_reads_official_schema_and_labels(tmp_path: Path) -> None:
    schema = tmp_path / "a.xsd"
    schema.write_text(
        '<x:schema xmlns:x="http://www.w3.org/2001/XMLSchema"'
        ' xmlns:i="http://www.xbrl.org/2003/instance">'
        '<x:element id="ifrs_Assets" name="Assets" type="i:monetaryItemType"'
        ' i:periodType="instant" i:balance="debit"/></x:schema>'
    )
    assert read_elements(schema, "ifrs-full") == {"ifrs-full_Assets": MONEY}
    linkbase = tmp_path / "a.xml"
    linkbase.write_text(
        '<l:linkbase xmlns:l="http://www.xbrl.org/2003/linkbase"'
        ' xmlns:x="http://www.w3.org/1999/xlink"><l:labelLink>'
        '<l:loc x:label="a" x:href="a.xsd#dart_A"/>'
        '<l:label x:label="b" x:role="http://www.xbrl.org/2003/role/label">Assets</l:label>'
        '<l:labelArc x:from="a" x:to="b"/></l:labelLink></l:linkbase>'
    )
    assert read_labels(linkbase) == {"dart_A": "Assets"}
