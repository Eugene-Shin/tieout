"""정정신고서에 적힌 사유를 낱말로 나눈다. 뜻을 추측하지 않고, 낱말이 없으면 "분류 안 됨"이다."""

import re
from collections.abc import Iterable
from enum import StrEnum


class Reason(StrEnum):
    POLICY = "회계정책·기준서 변경"
    RESTATEMENT = "회계처리 오류 재작성"
    REISSUE = "재작성·재감사(원인 안 적음)"
    AUDIT = "감사·검토 결과 반영"
    PRESENTATION = "계정 분류·표시 변경"
    XBRL = "XBRL 작성 오류"
    CLERICAL = "기재 오류·누락"
    # "기재정정", "내용 수정"처럼 무엇이 잘못됐는지 적지 않은 것.
    GENERAL = "정정했다고만 적음"
    UNKNOWN = "분류 안 됨"


# 위에서부터 먼저 맞는 것을 쓴다. 공백을 뺀 글자에 맞춘다.
_WORDS: tuple[tuple[Reason, re.Pattern[str]], ...] = (
    (
        Reason.POLICY,
        re.compile(
            r"회계정책(?:의)?변경|정책변경|회계기준(?:의)?변경|기준서.{0,30}(?:적용|도입)|소급적용"
        ),
    ),
    (
        Reason.RESTATEMENT,
        re.compile(
            r"오류수정|수정오류|회계(?:처리)?(?:상)?(?:의)?오류|회계처리.{0,40}(?:오류|정정|수정|변경)"
            r"|(?:수익|매출)인식|진행률.{0,10}(?:오류|정정)"
            r"|(?<!기재)(?<!작성)오류.{0,80}재작성|감리|증권선물위원회|횡령|배임|분식|전기오류|손상차손|과대계상|과소계상"
        ),
    ),
    # 회계정책을 바꿔도 재무제표를 다시 작성한다. 이유를 적지 않았으면 오류로 보지 않는다.
    (Reason.REISSUE, re.compile(r"재작성|재감사")),
    (
        Reason.AUDIT,
        re.compile(
            r"(?:감사|검토)(?:보고서)?(?:결과|의견|과정|완료|수정|종료|후|에따른|제출|받은|발행|재발행)"
            r"|외부감사(?:인)?|회계감사|감사인|검토인|감사보고서"
        ),
    ),
    (
        Reason.PRESENTATION,
        re.compile(
            r"재분류|분류(?:오류|변경)|계정(?:과목)?(?:대체|변경|분류|명)|표시(?:방법|오류|변경)"
        ),
    ),
    (Reason.XBRL, re.compile(r"XBRL|서식입력|편집기", re.IGNORECASE)),
    (
        Reason.CLERICAL,
        re.compile(
            r"오기|오타|오류|착오|누락|잘못|미기재|단순|실수|오표기|오입력|오적용|부적정|불일치"
        ),
    ),
    (Reason.GENERAL, re.compile(r"정정|수정|변경|추가|보완|미흡|기재")),
)


def classify_reasons(reasons: Iterable[str]) -> Reason:
    text = re.sub(r"\s", "", "|".join(reasons))
    return next((reason for reason, words in _WORDS if words.search(text)), Reason.UNKNOWN)
