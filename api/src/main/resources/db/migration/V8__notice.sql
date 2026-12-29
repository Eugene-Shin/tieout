-- 화면 위에 띄우는 알림. 운영자가 직접 넣는다(docs/service.md).
CREATE TABLE notice (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- 비어 있으면 로그인하지 않은 사람까지 모두에게 보인다.
    account_id  uuid REFERENCES account ON DELETE CASCADE,
    title       text NOT NULL,
    body        text NOT NULL,
    -- 자세한 내용이 있는 화면. 우리 화면만 적는다.
    link        text CHECK (link ~ '^/[a-z]'),
    shown_from  timestamptz NOT NULL DEFAULT now(),
    shown_until timestamptz NOT NULL
);
