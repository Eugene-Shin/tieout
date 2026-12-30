-- 로그인하고 연 화면이면 그 계정. 계정을 지우면 비운다.
ALTER TABLE visit ADD COLUMN account_id uuid REFERENCES account ON DELETE SET NULL;
CREATE INDEX visit_account ON visit (account_id) WHERE account_id IS NOT NULL;
