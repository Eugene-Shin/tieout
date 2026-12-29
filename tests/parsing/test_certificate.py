from datetime import date

import pytest

from worker.parsing.certificate import Entry, read_entries


def _period(text: str) -> tuple[date | None, date | None]:
    (entry,) = read_entries(text)
    return entry.start, entry.end


@pytest.mark.parametrize(
    "text",
    [
        "ISMS(2023.1.5 ~ 2026.1.4)",
        "ISMS (유효기간 : 2023. 01. 05. ~ 2026. 01. 04.)",
        "ISMS 2023년 1월 5일 ~ 2026년 1월 4일",
        "ISMS('23.1.5~'26.1.4)",
        "ISMS(23. 01. 05 - 26. 01. 04)",
        "ISMS(2023-01-05 ~ 2026-01-04)",
        "ISMS(2023/01/05 ∼ 2026/01/04)",
        "ISMS 2023.01.05부터 2026.01.04까지",
    ],
)
def test_reads_the_ways_companies_write_a_period(text: str) -> None:
    assert _period(text) == (date(2023, 1, 5), date(2026, 1, 4))


def test_a_month_without_a_day_covers_the_whole_month() -> None:
    (entry,) = read_entries("PCI-DSS(2017년 7월 17일 ~ 2020.2)")
    assert (entry.start, entry.end) == (date(2017, 7, 17), date(2020, 2, 29))
    assert not entry.has_days
    (entry,) = read_entries("PCI-DSS(2017.7.17 ~ 2020.2.29)")
    assert entry.has_days


def test_a_date_that_does_not_exist_is_left_empty() -> None:
    (entry,) = read_entries("ISMS(2023.2.30 ~ 2026.13.1)")
    assert (entry.start, entry.end) == (None, None)
    assert entry.written == "2023.2.30 ~ 2026.13.1"


def test_the_name_may_be_on_the_line_above() -> None:
    (entry,) = read_entries("정보보호 관리체계(ISMS) 인증\n(유효기간 : 2023.03.22~2026.03.21)")
    assert entry.name == "정보보호 관리체계(ISMS) 인증 (유효기간 :"
    assert entry.is_isms


def test_each_line_is_an_entry_with_or_without_a_period() -> None:
    first, second, third = read_entries(
        "- ISMS-P (2020.05.27. ~ 2023.05.26)\n\n- ISO 27001\n- 모의해킹 점검"
    )
    assert (first.name, first.written) == ("- ISMS-P (", "2020.05.27. ~ 2023.05.26")
    assert (second.name, second.written, second.start) == ("- ISO 27001", None, None)
    assert third.name == "- 모의해킹 점검"


def test_two_periods_on_one_line_keep_their_own_names() -> None:
    first, second = read_entries("ISMS(2023.1.5~2026.1.4), ISO 27001(2022.3.1~2025.2.28)")
    assert first.is_isms
    assert not second.is_isms


@pytest.mark.parametrize("between", [", ", "\n", " 및 (유효기간 : "])
def test_a_period_without_a_name_belongs_to_the_certificate_before_it(between: str) -> None:
    text = f"ISMS-P 인증 2023.7.1~2026.6.30{between}2026.7.1~2029.6.30"
    first, second = read_entries(text)
    assert first.name == second.name == "ISMS-P 인증"
    assert second.is_isms
    assert (second.start, second.end) == (date(2026, 7, 1), date(2029, 6, 30))


def test_consulting_periods_do_not_become_validity_periods_when_repeated() -> None:
    entries = read_entries("ISMS 컨설팅 2023.1.1~2023.3.1, 2024.1.1~2024.3.1")
    assert all(entry.written is None and not entry.is_isms for entry in entries)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("ISMS 인증", True),
        ("ISMS-P", True),
        ("정보보호 관리체계 : IDC 서비스 운영", True),
        ("정보보호및 개인정보 관리체계", True),
        ("정보보호 및 개인정보보호 관리체계 인증", True),
        # 옛 PIMS는 다른 제도다.
        ("개인정보보호 관리체계", False),
        ("H-ISMS TISAC", False),
        ("ISO/IEC 27001", False),
        # 기간에 가장 가까운 이름을 따른다.
        ("ISMS, ISO 27001", False),
        ("ISO 27001, ISMS", True),
        # ISO 이름 뒤의 우리말은 그 ISO 인증의 풀이일 수 있다.
        ("ISO27001 (국제 정보보호 관리체계)", False),
        # 기간이 3년으로 정해지지 않은 것.
        ("ISMS 예비인증", False),
        ("ISMS 관리등급", False),
    ],
)
def test_tells_isms_from_other_certificates(name: str, expected: bool) -> None:
    (entry,) = read_entries(name)
    assert entry.is_isms is expected


def test_a_period_of_consulting_is_not_a_validity_period() -> None:
    (entry,) = read_entries("ISMS 인증 컨설팅 수행 (2023.01 ~ 2023.11)")
    assert entry == Entry("ISMS 인증 컨설팅 수행 (", None, None, None, False, False)


@pytest.mark.parametrize("text", ["해당사항 없음", " - 해당 사항 없음.\n", "없음", "해당없음", "-"])
def test_no_certificate_has_no_entries(text: str) -> None:
    assert read_entries(text) == ()


def test_blank_is_not_the_same_as_no_certificate() -> None:
    with pytest.raises(ValueError, match="빈칸"):
        read_entries("  \n")
