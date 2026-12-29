-- 계정. 이름과 이메일은 받지 않는다.
CREATE TABLE account (
    id            uuid PRIMARY KEY,
    -- carried_on에 쓴 수 가운데 요청 기록(request)에 없는 것. 공시 전 파일의 검증과, 같은 로그인으로 만들어
    -- 그날 지운 계정이 쓴 것이다.
    carried_on    date NOT NULL,
    carried       integer NOT NULL,
    carried_model integer NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now()
);

-- 계정에 연결된 로그인.
CREATE TABLE login (
    provider      text NOT NULL CHECK (provider IN ('NAVER', 'KAKAO', 'GOOGLE')),
    -- 로그인 서비스가 우리 앱에만 알려 주는 이용자 식별자.
    subject       text NOT NULL,
    account_id    uuid NOT NULL REFERENCES account ON DELETE CASCADE,
    -- 연결을 해제할 때 로그인 서비스에도 알리려고 암호화해 둔다. 다른 데에는 쓰지 않는다.
    refresh_token bytea,
    created_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (provider, subject),
    UNIQUE (account_id, provider)
);

-- 지운 계정이 그날 쓴 수. 지우고 다시 가입해 한도를 늘리지 못하게 하루만 둔다.
CREATE TABLE deleted_usage (
    -- 로그인 서비스와 식별자의 HMAC. 원래 값은 알 수 없다.
    login_hash bytea NOT NULL,
    day        date NOT NULL,
    used       integer NOT NULL,
    used_model integer NOT NULL,
    PRIMARY KEY (login_hash, day)
);

ALTER TABLE request ADD COLUMN account_id uuid REFERENCES account ON DELETE CASCADE;
CREATE INDEX request_account ON request (account_id, created_at DESC);

-- 모델을 돌린 시간. 계정과 함께 요청이 지워져도 그 달에 쓴 시간은 남아야 해서 따로 센다.
ALTER TABLE request DROP COLUMN model_seconds;
CREATE TABLE model_usage (
    day     date PRIMARY KEY,
    seconds double precision NOT NULL
);

GRANT SELECT (account_id) ON request TO ${worker};
GRANT SELECT, INSERT, UPDATE ON model_usage TO ${worker};
