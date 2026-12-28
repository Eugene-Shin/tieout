"""모은 전후 짝에서 바뀐 금액과 정정사유를 읽어 평가셋 후보와 유형 분포를 만든다.

    uv run python -m eval.corrections.build --train 학습에_쓴_회사.json ...

- `data/corrections/pairs.jsonl`: 짝마다 바뀐 금액, 모양, 사유. 평가셋의 원본이다.
- `data/corrections/companies.json`: 쓴 회사와 접수번호. 학습 데이터에서 이 회사를 뺀다.
- `data/corrections/summary.json`: 유형별 건수.

규칙 엔진은 부르지 않는다. 규칙을 이 자료에 맞추면 평가가 되지 않기 때문이다.
"""

import argparse
import json
import sys
from collections import Counter
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from decimal import Decimal
from enum import StrEnum
from itertools import repeat
from pathlib import Path
from typing import Any

from eval.corrections.collect import COLLECTED, RAW, Collected, Status, load_collected
from eval.corrections.diff import Change, PairDiff, Pattern, compare_reports
from eval.corrections.notice import Notice, decode_document, read_notice
from eval.corrections.reason import Reason, classify_reasons
from worker.parsing.xbrl import XbrlFormatError

OUTPUT = COLLECTED.parent


class Kind(StrEnum):
    """짝을 평가에 어떻게 쓸지. 확실하지 않으면 오류로 세지 않는다."""

    CLERICAL = "잘못 적은 금액을 고침"
    RESTATED = "회계처리 오류를 고쳐 다시 작성"
    POLICY = "회계정책 변경으로 다시 작성"
    UNCLEAR = "금액은 바뀌었지만 이유가 불분명"
    STRUCTURE = "빠진 금액 추가·삭제만"
    UNCHANGED = "XBRL 금액은 그대로"


_KINDS = {
    Reason.POLICY: Kind.POLICY,
    Reason.RESTATEMENT: Kind.RESTATED,
    Reason.PRESENTATION: Kind.CLERICAL,
    Reason.XBRL: Kind.CLERICAL,
    Reason.CLERICAL: Kind.CLERICAL,
}


def kind_of(diff: PairDiff, reason: Reason) -> Kind:
    if not diff.changes:
        return Kind.UNCHANGED
    if not diff.has_changed_amount:
        return Kind.STRUCTURE
    return _KINDS.get(reason, Kind.UNCLEAR)


def reason_of(notice: Notice) -> Reason:
    """사유 칸에서 알 수 없으면 정정신고서 앞부분에서 찾는다."""
    found = classify_reasons(notice.reasons)
    if found not in {Reason.UNKNOWN, Reason.GENERAL}:
        return found
    # 양식의 제목에 "정정"이 늘 들어 있어, 정정했다는 말만 찾은 것은 새로 안 것이 없다.
    elsewhere = classify_reasons([notice.text[:500]])
    return found if elsewhere is Reason.GENERAL else elsewhere


def main_pattern(changes: Sequence[Change]) -> Pattern:
    """바뀐 금액의 절반 이상이 한 가지 모양이면 그 모양, 아니면 "그 밖의 금액"이다.

    금액을 많이 고치면 부호나 한 글자만 다른 것이 우연히 섞이므로 하나만 보고 정하지 않는다.
    """
    structural = {Pattern.ADDED, Pattern.REMOVED}
    patterns = [change.pattern for change in changes]
    patterns = [pattern for pattern in patterns if pattern not in structural] or patterns
    pattern, count = Counter(patterns).most_common(1)[0]
    return pattern if count * 2 >= len(patterns) else Pattern.AMOUNT


def build_row(pair: Collected, raw: Path) -> dict[str, Any]:
    notice = read_notice(decode_document((raw / "notice" / f"{pair.after}.xml").read_bytes()))
    reason = reason_of(notice)
    row: dict[str, Any] = {
        "corp": pair.corp_code,
        "name": pair.corp_name,
        "report": pair.report_name,
        "before": pair.before,
        "after": pair.after,
        "reason": reason.value,
        "reason_text": list(notice.reasons),
        "items": [item.item for item in notice.items],
        "ordered": any(item.ordered for item in notice.items),
    }
    try:
        diff = compare_reports(_xbrl(raw, pair.before or ""), _xbrl(raw, pair.after))
    except XbrlFormatError as problem:
        return {**row, "kind": None, "problem": str(problem)}
    return {
        **row,
        "kind": kind_of(diff, reason).value,
        "compared": diff.compared,
        "formulas": diff.formulas,
        "assets": None if diff.assets is None else str(diff.assets),
        "pattern": main_pattern(diff.changes).value if diff.changes else None,
        "changes": [_change(change) for change in diff.changes],
    }


def _xbrl(raw: Path, rcept_no: str) -> Path:
    return next((raw / "xbrl").glob(f"{rcept_no}_*.zip"))


def _change(change: Change) -> dict[str, Any]:
    return {
        "concept": change.concept,
        "label": change.label,
        "statements": list(change.statements),
        "period": str(change.period),
        "dimensions": sorted(member for _, member in change.dimensions),
        "before": None if change.before is None else str(change.before),
        "after": None if change.after is None else str(change.after),
        "pattern": change.pattern.value,
    }


def summarize(collected: Sequence[Collected], rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    return {
        "살펴본 정정공시": len(collected),
        "살펴본 결과": Counter(row.status.value for row in collected),
        "짝의 종류": Counter(row["kind"] or "읽지 못함" for row in rows),
        **{
            kind.value: _distribution([row for row in rows if row["kind"] == kind])
            for kind in (Kind.CLERICAL, Kind.RESTATED)
        },
    }


def _distribution(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    return {
        "회사 수": len({row["corp"] for row in rows}),
        "사유": Counter(row["reason"] for row in rows),
        "대표 모양": Counter(row["pattern"] for row in rows),
        "그 모양이 하나라도 있는 짝": Counter(
            pattern for row in rows for pattern in {c["pattern"] for c in row["changes"]}
        ),
        "계산식을 고친 짝": sum(row["formulas"] > 0 for row in rows),
        "고친 재무제표": Counter(
            name
            for row in rows
            for name in {s for change in row["changes"] for s in change["statements"]}
        ),
        "자산총계": Counter(_assets_band(row["assets"]) for row in rows),
        "바뀐 금액 수": Counter(_size(len(row["changes"])) for row in rows),
        "접수 연도": Counter(row["after"][:4] for row in rows),
        "정정요구·명령": sum(row["ordered"] for row in rows),
    }


def _size(changes: int) -> str:
    return "1~3개" if changes <= 3 else "4~20개" if changes <= 20 else "21개 이상"


def _assets_band(assets: str | None) -> str:
    if assets is None:
        return "알 수 없음"
    hundred_million = Decimal(assets) / 10**8
    bands = ((1_000, "1천억 원 미만"), (5_000, "5천억 원 미만"), (20_000, "2조 원 미만"))
    return next((name for limit, name in bands if hundred_million < limit), "2조 원 이상")


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="정정공시 평가셋 후보와 유형 분포를 만든다")
    parser.add_argument(
        "--train", type=Path, nargs="*", default=[], help='학습에 쓴 회사: {"train": [{"corp": …}]}'
    )
    options = parser.parse_args(arguments)
    trained = {
        row["corp"]
        for path in options.train
        for row in json.loads(path.read_text(encoding="utf-8"))["train"]
    }
    collected = [row for row in load_collected(COLLECTED) if row.corp_code not in trained]
    pairs = [row for row in collected if row.status is Status.PAIR]
    with ProcessPoolExecutor() as pool:
        rows = list(pool.map(build_row, pairs, repeat(RAW), chunksize=8))
    companies = [
        {key: row[key] for key in ("corp", "name", "before", "after", "kind")} for row in rows
    ]
    _write(OUTPUT / "pairs.jsonl", "".join(f"{_json(row)}\n" for row in rows))
    _write(OUTPUT / "companies.json", _json(companies, indent=1))
    summary = _json(summarize(collected, rows), indent=2)
    _write(OUTPUT / "summary.json", summary)
    print(summary)
    return 0


def _json(value: object, indent: int | None = None) -> str:
    return json.dumps(value, ensure_ascii=False, indent=indent)


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
