import json
import re
import tempfile
import threading
import urllib.request
import zipfile
from collections.abc import Iterator
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from tests import kisa_builder
from tests.body_builder import (
    balance_sheet,
    build_body,
    build_draft,
    cover,
    document,
    table_group,
)
from tests.harness.test_explain import text
from tests.harness.test_link import CASH, GOODS, RECEIVABLE, STOCK, TRADE, body, picks
from tests.harness.test_pipeline import filing
from tests.statements_builder import Tagged, audited, report, tagged
from tests.xbrl_builder import FactSpec, ReportSpec, build, write_zip
from worker.service import upload
from worker.service.classify import classify


@pytest.fixture
def port(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[int]:
    folder = tmp_path / "받은 파일"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    server = ThreadingHTTPServer(("127.0.0.1", 0), upload.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()
    assert list(folder.iterdir()) == [], "받은 파일이 남았다"


def send(port: int, *files: bytes, sizes: str | None = None) -> tuple[int, dict[str, Any]]:
    connection = HTTPConnection("127.0.0.1", port, timeout=60)
    header = sizes if sizes is not None else ",".join(str(len(file)) for file in files)
    connection.request("POST", "/verify", b"".join(files), {"X-Sizes": header})
    response = connection.getresponse()
    return response.status, json.loads(response.read())


def analyze(port: int, answers: dict[str, Any], *files: bytes) -> dict[str, Any]:
    connection = HTTPConnection("127.0.0.1", port, timeout=60)
    known = json.dumps(answers).encode()
    headers = {"X-Sizes": ",".join(str(len(file)) for file in files), "X-Answers": str(len(known))}
    connection.request("POST", "/analyze", b"".join((*files, known)), headers)
    response = connection.getresponse()
    assert response.status == 200
    decoded: dict[str, Any] = json.loads(response.read())
    return decoded


def ratios(folder: Path) -> Path:
    good, wrong = (
        (2026, "가", 1000, 80, 8.0, 100, 10, 10.0),
        (2026, "나", 1000, 80, 3.0, 100, 10, 10.0),
    )
    return kisa_builder.build(folder / "a.xlsx", [good, wrong, wrong])


def test_a_filing_is_verified_and_forgotten(port: int, tmp_path: Path) -> None:
    body = build_body(tmp_path / "본문.zip").read_bytes()
    status, answer = send(port, body, filing(tmp_path).read_bytes())
    assert status == 200
    assert answer["result"]["counts"]["errors"] == 1
    assert "비공개회사" not in json.dumps(answer, ensure_ascii=False)


def test_a_report_not_yet_opened_is_refused(
    port: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TIEOUT_REPORTS", "ANNUAL")
    fact = FactSpec("ifrs-full_Assets", "1", period="2025-06-30")
    spec = ReportSpec([fact], [], document={"DocumentTitle": [("ko", "반기보고서")]})
    half = build(tmp_path / "반기.zip", spec).read_bytes()
    assert send(port, half)[1] == {
        "failure": "지금은 사업보고서만 검증할 수 있습니다.",
        "refused": True,
    }
    spec = ReportSpec([fact], [], document={"DocumentTitle": [("ko", "1분기보고서")]})
    quarter = build(tmp_path / "분기.zip", spec).read_bytes()
    assert "사업보고서만" in send(port, quarter)[1]["failure"]
    monkeypatch.delenv("TIEOUT_REPORTS")
    assert all("result" in send(port, each)[1] for each in (half, quarter))


def test_each_line_of_a_security_disclosure_is_its_own_issue(port: int, tmp_path: Path) -> None:
    _, answer = send(port, ratios(tmp_path).read_bytes())
    result = answer["result"]
    assert result["report"] == "정보보호 공시"
    assert [(i["kind"], i["periods"][0]["lines"][0]["line"]) for i in result["issues"]] == [
        ("ratio", 3),
        ("ratio", 4),
    ]
    assert len(result["issues"][0]["periods"]) == 1


def test_certificates_on_one_line_are_told_apart(port: int, tmp_path: Path) -> None:
    text = (
        "- ISMS (2023.1.5 ~ 2026.1.14)\n- ISMS (2024.1.5 ~ 2027.1.4)\n- ISMS (2024.2.1 ~ 2026.1.31)"
    )
    row = (2026, "가", 1000, 80, 8.0, 100, 10, 10.0, text)
    path = kisa_builder.build(tmp_path / "a.xlsx", [row])
    issues = send(port, path.read_bytes())[1]["result"]["issues"]
    assert [(i["kind"], i["account"], i["cause"]) for i in issues] == [("days", "ISMS", "기간")] * 2
    assert [len(issue["periods"]) for issue in issues] == [1, 1]
    assert "차이 9일" in issues[0]["periods"][0]["expression"]


@pytest.mark.parametrize(
    "sizes", ["", "0", "-1", "a", "1,1,1,1,1", str(upload.MAX_FILE_BYTES + 1), "²"]
)
def test_a_wrong_size_is_not_read(port: int, sizes: str) -> None:
    assert send(port, sizes=sizes)[0] == 400


def test_no_more_than_a_few_run_at_once(port: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(upload.Handler, "_turns", threading.BoundedSemaphore(1))
    monkeypatch.setattr(upload, "_WAIT_SECONDS", 0.1)
    with upload.Handler._turns:
        assert send(port, b"x")[0] == 503
    assert send(port, b"x")[0] == 200
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/health") as response:
        assert response.status == 200


def test_files_that_cannot_be_verified_are_explained(port: int, tmp_path: Path) -> None:
    xbrl = filing(tmp_path).read_bytes()
    body = build_body(tmp_path / "본문.zip").read_bytes()
    security = ratios(tmp_path).read_bytes()
    empty = tmp_path / "빈.zip"
    with zipfile.ZipFile(empty, "w") as archive:
        archive.writestr("a.txt", "비밀")
    for files, message in (
        ((b"text",), "만 검증할 수 있습니다"),
        ((empty.read_bytes(),), "들어 있지 않은"),
        ((body, body), "두 개"),
        ((xbrl, xbrl), "두 개"),
        ((xbrl, security), "따로"),
    ):
        assert message in send(port, *files)[1]["failure"]


def test_a_harmful_file_stops_only_itself(port: int, tmp_path: Path) -> None:
    """바깥 파일을 가리키는 XML과, 풀면 몇 배로 커지는 XML."""
    secret = tmp_path / "secret"
    secret.write_text("비밀값")
    laughs = "".join(f'<!ENTITY a{n} "{f"&a{n - 1};" * 10}">' for n in range(1, 10))
    for entities, name in (
        (f'<!ENTITY x SYSTEM "file://{secret}">', "x"),
        (f'<!ENTITY a0 "ㅋㅋㅋㅋ">{laughs}', "a9"),
    ):
        path = tmp_path / "harmful.zip"
        with zipfile.ZipFile(filing(tmp_path)) as source, zipfile.ZipFile(path, "w") as target:
            for member in source.namelist():
                text = source.read(member).decode()
                if member.endswith(".xbrl"):
                    # 첫 요소 바로 안쪽에 넣는다.
                    text = re.sub(r"^<\?xml.*?\?>", "", text).lstrip()
                    end = text.index(">") + 1
                    text = f"<!DOCTYPE r [{entities}]>{text[:end]}&{name};{text[end:]}"
                target.writestr(member, text)
        status, answer = send(port, path.read_bytes())
        assert status == 200
        assert "비밀값" not in json.dumps(answer, ensure_ascii=False)
    assert "result" in send(port, filing(tmp_path).read_bytes())[1]


def test_files_are_told_apart_by_what_they_hold(tmp_path: Path) -> None:
    path = tmp_path / "이름은.xlsx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("../../etc/a.xbrl", "0")
    assert classify([path]).xbrl == path


def test_a_draft_is_read_as_the_body(port: int, tmp_path: Path) -> None:
    xbrl = filing(tmp_path).read_bytes()
    table = balance_sheet(("자산합계", "1,204,000,000", "1,101,000,000"))
    draft = build_draft(tmp_path / "초안.dsd", table_group(table)).read_bytes()
    filed = build_body(tmp_path / "본문.zip", table).read_bytes()
    counts = [send(port, *files)[1]["result"]["counts"] for files in ((draft, xbrl), (filed, xbrl))]
    assert counts[0] == counts[1] != send(port, xbrl)[1]["result"]["counts"]
    audit = build_draft(tmp_path / "감사.dsd", code="00760").read_bytes()
    assert "사업보고서 파일(.dsd)과" in send(port, audit, xbrl)[1]["failure"]


def draft(path: Path, text: str) -> bytes:
    return write_zip(path, {"contents.xml": text, "meta.xml": "<meta/>"}).read_bytes()


def drafts(folder: Path, *, company: str = "00000001", year: str = "2025") -> list[bytes]:
    """사업보고서 .dsd와 감사보고서 .dsd. 본문의 부채가 감사보고서와 다르다."""
    names = {"자산총계": "ifrs-full_Assets", "부채총계": "ifrs-full_Liabilities"}
    amounts = (("자산총계", "9,000,000", "8,000,000"), ("부채총계", "3,500,000", "2,000,000"))
    table = tagged("BS_S", *(Tagged(name, names[name], both) for name, *both in amounts))
    right = (("자산총계", "", *amounts[0][1:]), ("부채총계", "", "3,000,000", "2,000,000"))
    audit = report(audited("재무상태표", *right), first=cover(company, year))
    return [
        draft(folder / "본문.dsd", document(cover(), table)),
        draft(folder / "감사.dsd", audit),
    ]


def test_drafts_are_verified_without_xbrl(
    port: int, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO")
    body, audit = drafts(tmp_path)
    result = send(port, body, audit)[1]["result"]
    (issue,) = result["issues"]
    assert (issue["rule"], issue["verdict"], issue["account"]) == (
        "audited-statement-amount",
        "불일치 가능성",
        "부채총계",
    )
    files = [line["file"] for line in issue["periods"][0]["lines"]]
    assert files == ["contents.xml", "감사보고서 contents.xml"]
    assert (result["report"], result["period"]) == ("사업보고서", "2025-01-01~2025-12-31")
    reasons = {(item["rule"], item["reason"]) for item in result["unverifiable"]}
    assert ("xbrl-calculation-linkbase", "XBRL 파일이 없어 비교하지 않음") in reasons
    assert caplog.messages == ["본문에서 찾지 못함: 주석 표 없음"]


def test_a_draft_alone_is_not_compared_with_the_audit(port: int, tmp_path: Path) -> None:
    body, _ = drafts(tmp_path)
    result = send(port, body)[1]["result"]
    assert result["issues"] == []
    reasons = {(item["rule"], item["reason"]) for item in result["unverifiable"]}
    assert ("audited-statement-amount", "첨부된 감사보고서가 없음") in reasons


def test_a_draft_without_marked_statements_is_not_judged(
    port: int, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO")
    _, audit = drafts(tmp_path)
    result = send(port, draft(tmp_path / "빈.dsd", document(cover())), audit)[1]["result"]
    assert result["counts"]["consistent"] == result["counts"]["issues"] == 0
    assert caplog.messages == ["본문에서 찾지 못함: 재무제표 없음, 주석 표 없음"]


def test_files_of_different_reports_are_not_compared(port: int, tmp_path: Path) -> None:
    body, _ = drafts(tmp_path)
    other = drafts(tmp_path, company="00000002")[1]
    old = drafts(tmp_path, year="2024")[1]
    assert "회사가 서로" in send(port, body, other)[1]["failure"]
    assert "사업연도가 서로" in send(port, body, old)[1]["failure"]
    undated = re.sub("<TU AUNIT=.PERIODFROM.*?</TU>", "", cover())
    alone = draft(tmp_path / "시작일 없음.dsd", report(first=undated))
    assert "result" in send(port, body, alone)[1]
    # XBRL에 적힌 회사는 파일을 읽은 뒤에 안다.
    body = draft(tmp_path / "남.dsd", document(cover("00000002")))
    assert "회사가 서로" in send(port, body, filing(tmp_path).read_bytes())[1]["failure"]


def test_other_documents_are_refused(
    port: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TIEOUT_REPORTS", "ANNUAL")
    half = draft(tmp_path / "반기.dsd", document(code="11012"))
    assert send(port, half)[1] == {
        "failure": "지금은 사업보고서만 검증할 수 있습니다.",
        "refused": True,
    }
    other = draft(tmp_path / "증권.dsd", document(code="10001"))
    assert "아닌 DART 문서" in send(port, other)[1]["failure"]


def test_questions_are_only_collected_until_they_are_answered(
    port: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TIEOUT_MODEL", "gemma-4-26b-a4b-gemini")
    files = (
        filing(tmp_path).read_bytes(),
        body(tmp_path, [CASH, RECEIVABLE, STOCK], [CASH, TRADE, GOODS]).read_bytes(),
    )
    collected = analyze(port, {}, *files)
    assert set(collected) == {"questions"}
    # 답을 받아야 다음 것을 묻는 일 없이 한꺼번에 모은다: 원인 하나와 이을 줄 둘.
    assert len(collected["questions"]) == 3
    sent = json.dumps(collected, ensure_ascii=False)
    # 회사 이름과 파일 이름은 넣지 않는다.
    assert "비공개회사" not in sent
    assert "예시" not in sent
    reply = {"finished": True, "model": "m", "usage": {}, "seconds": 1.0}
    answers = {q["key"]: reply | {"content": picks(None)} for q in collected["questions"]}
    answers[collected["questions"][0]["key"]] = reply | {"content": text()}
    result = analyze(port, answers, *files)["result"]
    assert result["model"] == "gemma-4-26b-a4b-gemini"
    assert result["issues"][0]["explanation"]["label"] == "재고"


def test_without_a_model_nothing_is_analyzed(port: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TIEOUT_MODEL", raising=False)
    connection = HTTPConnection("127.0.0.1", port, timeout=60)
    connection.request("POST", "/analyze", b"x{}", {"X-Sizes": "1", "X-Answers": "2"})
    assert connection.getresponse().status == 400
