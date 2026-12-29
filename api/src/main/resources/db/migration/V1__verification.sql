-- 상장사 고유번호. 워커가 OpenDART에서 받아 채운다.
CREATE TABLE company (
    corp_code  text PRIMARY KEY CHECK (corp_code ~ '^\d{8}$'),
    name       text NOT NULL,
    stock_code text NOT NULL
);
CREATE INDEX company_name ON company (lower(name));

CREATE TABLE filing (
    rcept_no text PRIMARY KEY CHECK (rcept_no ~ '^\d{14}$'),
    company  text NOT NULL,
    -- 예: 사업보고서 (2025.12)
    title    text NOT NULL
);

-- 검증 결과. 같은 공시를 같은 규칙과 모델로 검증한 결과는 하나만 두고 함께 쓴다.
CREATE TABLE verification (
    id           uuid PRIMARY KEY,
    rcept_no     text NOT NULL REFERENCES filing,
    -- 규칙과 검증 코드의 해시.
    engine       text NOT NULL,
    -- 코드로만 검증했으면 NULL.
    model        text,
    issues       integer NOT NULL,
    errors       integer NOT NULL,
    unverifiable integer NOT NULL,
    result       jsonb NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE NULLS NOT DISTINCT (rcept_no, engine, model)
);

-- 검증 요청이자 작업 대기열. 워커가 stage별로 FOR UPDATE SKIP LOCKED로 꺼낸다.
CREATE TABLE request (
    id              uuid PRIMARY KEY,
    -- 요청한 그대로의 값. 접수번호이거나 회사, 사업연도, 보고서다.
    company         text,
    corp_code       text,
    year            integer,
    report          text CHECK (report IN ('ANNUAL', 'HALF', 'Q1', 'Q3')),
    rcept_no        text CHECK (rcept_no ~ '^\d{14}$'),
    with_model      boolean NOT NULL,
    -- 넣을 때 같은 사람이 먼저 넣고 기다리던 검증의 수. 작은 것부터 꺼내, 여러 건을 넣은 사람이
    -- 다른 사람을 막지 않게 한다.
    turn            integer NOT NULL DEFAULT 0,
    -- CODE: 규칙과 계산으로 검증. MODEL: 그 결과에 모델의 매핑과 원인을 더함.
    stage           text NOT NULL DEFAULT 'CODE' CHECK (stage IN ('CODE', 'MODEL')),
    state           text NOT NULL DEFAULT 'QUEUED'
        CHECK (state IN ('QUEUED', 'RUNNING', 'DONE', 'FAILED')),
    step            text CHECK (step IN ('FETCH', 'VERIFY', 'MODEL')),
    -- 화면에 그대로 보여 주는 문장. 내부 오류는 적지 않는다.
    failure         text,
    -- 모델 단계를 마치지 못한 까닭. 코드 검증 결과는 그대로 쓴다.
    model_failure   text,
    -- 모델을 실제로 불렀는지. 저장된 결과를 다시 쓰면 false다.
    model_used      boolean NOT NULL DEFAULT false,
    verification_id uuid REFERENCES verification,
    attempts        integer NOT NULL DEFAULT 0,
    lease_until     timestamptz,
    model_seconds   double precision NOT NULL DEFAULT 0,
    created_at      timestamptz NOT NULL DEFAULT now(),
    finished_at     timestamptz,
    CHECK (rcept_no IS NOT NULL OR (company IS NOT NULL AND year IS NOT NULL AND report IS NOT NULL))
);
CREATE INDEX request_queue ON request (stage, turn, created_at) WHERE state IN ('QUEUED', 'RUNNING');
CREATE INDEX request_created ON request (created_at);

-- 워커가 켜질 때 올리는 규칙 목록. 한 줄만 있다.
CREATE TABLE rule_catalog (
    only_row   boolean PRIMARY KEY DEFAULT true CHECK (only_row),
    rules      jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

GRANT SELECT, INSERT, UPDATE, DELETE ON company TO ${worker};
GRANT SELECT, INSERT, UPDATE ON filing, rule_catalog TO ${worker};
GRANT SELECT, INSERT ON verification TO ${worker};
GRANT SELECT (id, company, corp_code, year, report, rcept_no, with_model, turn, stage, state, step,
              verification_id, attempts, lease_until, created_at),
      UPDATE (rcept_no, stage, state, step, failure, model_failure, model_used, verification_id, attempts,
              lease_until, model_seconds, finished_at)
    ON request TO ${worker};
