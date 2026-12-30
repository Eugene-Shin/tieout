-- 운영 화면에서 바꾸는 설정. 한 줄만 있다. 비어 있는 한도는 서버의 환경 변수를 쓴다.
CREATE TABLE setting (
    only_row            boolean PRIMARY KEY DEFAULT true CHECK (only_row),
    -- 끄면 새 AI 분석을 받지 않고, 기다리던 것도 켤 때까지 시작하지 않는다.
    model_open          boolean NOT NULL DEFAULT true,
    model_daily         integer CHECK (model_daily >= 0),
    account_model_daily integer CHECK (account_model_daily >= 0)
);
INSERT INTO setting DEFAULT VALUES;
GRANT SELECT ON setting TO ${worker};
