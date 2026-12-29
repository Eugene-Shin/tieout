-- 무엇에 언제 동의했는지. 파일의 이름이나 내용은 적지 않는다. 계정을 지우면 함께 지운다.
CREATE TABLE consent (
    account_id uuid NOT NULL REFERENCES account ON DELETE CASCADE,
    kind       text NOT NULL CHECK (kind IN ('TERMS', 'FILE_ANALYSIS')),
    -- 화면에 보여 준 문구의 버전(Consents.Kind).
    version    text NOT NULL,
    agreed_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX consent_account ON consent (account_id);
