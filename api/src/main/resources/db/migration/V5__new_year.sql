-- 아직 확인하지 않은 새 사업연도의 공시이면 그 연도. 목록에서 결과를 다 읽지 않고 알려고 따로 둔다.
ALTER TABLE verification
    ADD COLUMN new_year integer GENERATED ALWAYS AS ((result ->> 'newYear')::integer) STORED;
