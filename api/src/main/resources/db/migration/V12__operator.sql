-- 운영 화면을 쓸 수 있는 계정. 서버에서만 지정한다(infra/server/operator.sh).
CREATE TABLE operator (
    account_id uuid PRIMARY KEY REFERENCES account ON DELETE CASCADE,
    -- 마지막으로 맞힌 인증번호의 차례. 같은 번호를 두 번 받지 않는다.
    last_step  bigint,
    granted_at timestamptz NOT NULL DEFAULT now()
);

-- 운영자가 한 일. 계정을 지워도 남는다.
CREATE TABLE operator_log (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at         timestamptz NOT NULL DEFAULT now(),
    -- 서버에서 한 일이면 비어 있다.
    account_id uuid,
    address    inet,
    action     text NOT NULL,
    -- 무엇에 했는지. 계정이면 그 번호다.
    target     text,
    detail     text
);
CREATE INDEX operator_log_at ON operator_log (at DESC);
