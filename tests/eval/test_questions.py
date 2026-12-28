from collections import Counter

from eval.base_model.questions import (
    Cause,
    CauseAnswer,
    Kind,
    RowsAnswer,
    VerdictAnswer,
    load_questions,
)
from worker.verifier.finding import Verdict

QUESTIONS = load_questions()


def test_counts() -> None:
    assert len({question.id for question in QUESTIONS}) == 50
    assert Counter(question.kind for question in QUESTIONS) == {
        Kind.MAPPING: 20,
        Kind.CAUSE: 15,
        Kind.VERDICT: 15,
    }


def test_answers_cite_rows_that_the_prompt_shows() -> None:
    for question in QUESTIONS:
        assert all(f"| {row} |" in question.prompt for row in question.row_ids), question.id
        for answer in question.accept:
            match answer:
                case RowsAnswer(rows=rows):
                    assert set(rows) <= set(question.row_ids), question.id
                case CauseAnswer(cause=cause, row=row):
                    assert (row is None) is (cause is Cause.NONE), question.id
                    assert row is None or row in question.row_ids, question.id


def test_every_cause_and_verdict_is_asked() -> None:
    answers = [answer for question in QUESTIONS for answer in question.accept]
    assert {a.cause for a in answers if isinstance(a, CauseAnswer)} == set(Cause)
    assert {a.verdict for a in answers if isinstance(a, VerdictAnswer)} == {
        verdict.value for verdict in Verdict
    }


def test_every_question_names_its_source() -> None:
    for question in QUESTIONS:
        text = str(question.source)
        assert "dart.fss.or.kr" in text or "isds.kisa.or.kr" in text, question.id
