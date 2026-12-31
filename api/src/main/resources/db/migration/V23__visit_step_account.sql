-- 같은 IP 주소와 브라우저에서 여러 사람이 로그인하면 따로 센다. 계정을 지우면 비운다.
ALTER TABLE visit_step ADD COLUMN account_id uuid REFERENCES account ON DELETE SET NULL;
CREATE INDEX visit_step_account ON visit_step (account_id) WHERE account_id IS NOT NULL;
