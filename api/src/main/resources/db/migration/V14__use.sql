-- 날마다 기능을 쓴 수. 누가 썼는지는 없고, 계정을 지워도 남는다. API(tieout.visit.Uses)와 워커가 더한다.
CREATE TABLE daily_count (
    day   date NOT NULL,
    name  text NOT NULL,
    count integer NOT NULL,
    PRIMARY KEY (day, name)
);

-- 계정마다 기능을 쓴 수. 검증과 AI 분석은 request에 있어 여기에 적지 않는다.
CREATE TABLE account_use (
    account_id uuid NOT NULL REFERENCES account ON DELETE CASCADE,
    name       text NOT NULL,
    count      integer NOT NULL,
    last_at    timestamptz NOT NULL,
    PRIMARY KEY (account_id, name)
);

-- 방문이 검증과 AI 분석으로 이어졌는지 세는 표. visit과 같은 방문자를 가리키고 함께 지운다.
CREATE TABLE visit_step (
    at      timestamptz NOT NULL DEFAULT now(),
    address inet NOT NULL,
    browser bytea NOT NULL,
    step    text NOT NULL CHECK (step IN ('VERIFY', 'AI'))
);
CREATE INDEX visit_step_at ON visit_step (at);
-- 로그인한 채로 연 화면인지. 어느 계정인지는 적지 않는다.
ALTER TABLE visit ADD COLUMN signed_in boolean NOT NULL DEFAULT false;

GRANT SELECT, INSERT, UPDATE ON daily_count TO ${worker};
