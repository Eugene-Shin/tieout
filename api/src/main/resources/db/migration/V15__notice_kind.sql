-- GENERAL은 이용자가 닫을 수 있다. 약관 변경과 이용 제한은 알려야 하는 것이라 닫을 수 없다.
ALTER TABLE notice
    ADD COLUMN kind text NOT NULL DEFAULT 'GENERAL' CHECK (kind IN ('GENERAL', 'TERMS', 'RESTRICTION')),
    -- 운영자가 내린 때. 내린 것은 공지사항 화면에도 보이지 않는다.
    ADD COLUMN withdrawn_at timestamptz;
