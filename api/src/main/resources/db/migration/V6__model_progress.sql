-- AI 분석에서 물을 질문의 수, 지금까지 물은 수, 남은 시간(초)의 어림.
ALTER TABLE request
    ADD COLUMN model_questions    integer,
    ADD COLUMN model_asked        integer,
    ADD COLUMN model_seconds_left integer;

-- 모델에서 받은 답. 분석이 끊겨도 이어서 하고, 규칙이 바뀌어 다시 분석할 때도 같은 질문은 다시 묻지 않는다.
CREATE TABLE model_answer (
    rcept_no   text NOT NULL,
    -- 모델, 설정, 질문을 합친 SHA-256.
    key        text NOT NULL,
    reply      jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (rcept_no, key)
);

GRANT UPDATE (turn, model_questions, model_asked, model_seconds_left) ON request TO ${worker};
GRANT SELECT, INSERT, DELETE ON model_answer TO ${worker};
