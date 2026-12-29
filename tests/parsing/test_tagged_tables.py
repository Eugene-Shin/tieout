from pathlib import Path

import pytest

from tests.xbrl_builder import FactSpec, NoteTableSpec, ReportSpec, build, members, write_zip
from worker.parsing.model import Scope
from worker.parsing.xbrl import load_report

PPE, CLASSES = "ifrs-full_PropertyPlantAndEquipment", "ifrs-full_ClassesAxis"
FACTS = [FactSpec(PPE, "10")]
TABLE = NoteTableSpec(
    items={PPE: ["ifrs-full_Land"]},
    axes={CLASSES: {"ifrs-full_AllMember": ["ifrs-full_LandMember", "ifrs-full_TaxMember"]}},
)


def test_reads_items_and_member_hierarchy_of_a_note_table(tmp_path: Path) -> None:
    report = load_report(build(tmp_path / "r.zip", ReportSpec(FACTS, [], note_tables=[TABLE])))
    (table,) = report.note_tables
    assert table.name == TABLE.name
    assert table.defaults == {CLASSES: "ifrs-full_AllMember"}
    assert table.children["ifrs-full_AllMember"] == ("ifrs-full_LandMember", "ifrs-full_TaxMember")
    assert table.children[PPE] == ("ifrs-full_Land",)
    assert table.items >= {PPE, "ifrs-full_Land"}


@pytest.mark.parametrize(
    ("number", "scope"),
    [("D822100", Scope.CONSOLIDATED), ("D822105zo", Scope.SEPARATE), ("U800105a", Scope.SEPARATE)],
)
def test_last_digit_of_the_role_number_tells_the_scope(
    tmp_path: Path, number: str, scope: Scope
) -> None:
    spec = NoteTableSpec(items={PPE: []}, name=f"[{number}] 유형자산 | Disclosure")
    report = load_report(build(tmp_path / "r.zip", ReportSpec(FACTS, [], note_tables=[spec])))
    assert [table.scope for table in report.note_tables] == [scope]


def test_statement_tables_are_not_note_tables(tmp_path: Path) -> None:
    statement = NoteTableSpec(items={PPE: []}, name="[D610000] 자본변동표 - 연결 | Statement")
    report = load_report(build(tmp_path / "r.zip", ReportSpec(FACTS, [], note_tables=[statement])))
    assert report.note_tables == ()


def test_children_follow_the_declared_order(tmp_path: Path) -> None:
    files = members(ReportSpec(FACTS, [], note_tables=[TABLE]))
    name = next(n for n in files if n.endswith("_def.xml"))
    files[name] = files[name].replace('order="5"', 'order="9"')
    report = load_report(write_zip(tmp_path / "r.zip", files))
    children = report.note_tables[0].children["ifrs-full_AllMember"]
    assert children == ("ifrs-full_TaxMember", "ifrs-full_LandMember")


def test_report_without_definitions_has_no_note_tables(tmp_path: Path) -> None:
    report = load_report(build(tmp_path / "r.zip", ReportSpec(FACTS, [])))
    assert report.note_tables == ()
