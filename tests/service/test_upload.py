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
from tests.body_builder import balance_sheet, build_body, build_draft
from tests.harness.test_pipeline import filing
from tests.xbrl_builder import FactSpec, ReportSpec, build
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
    fact = FactSpec("ifrs-full_Assets", "1", period="2025-06-30")
    spec = ReportSpec([fact], [], document={"DocumentTitle": [("ko", "반기보고서")]})
    half = build(tmp_path / "반기.zip", spec).read_bytes()
    assert send(port, half)[1] == {"failure": "지금은 사업보고서만 검증할 수 있습니다."}
    monkeypatch.setenv("TIEOUT_REPORTS", "ANNUAL,HALF")
    assert "result" in send(port, half)[1]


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
    "sizes", ["", "0", "-1", "a", "1,1,1", str(upload.MAX_FILE_BYTES + 1), "²"]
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
        ((body,), "XBRL 파일과 함께"),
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
    draft = build_draft(tmp_path / "초안.dsd", table).read_bytes()
    filed = build_body(tmp_path / "본문.zip", table).read_bytes()
    counts = [send(port, *files)[1]["result"]["counts"] for files in ((draft, xbrl), (filed, xbrl))]
    assert counts[0] == counts[1] != send(port, xbrl)[1]["result"]["counts"]
    audit = build_draft(tmp_path / "감사.dsd", code="00760").read_bytes()
    assert "사업보고서 파일을" in send(port, audit, xbrl)[1]["failure"]
