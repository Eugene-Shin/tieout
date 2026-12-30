-- 일치와 검증 불가를 한 건씩 적은 목록(JSON을 gzip으로 줄인 것). 볼 때만 읽어 result와 나눈다.
-- 전에 저장한 결과에는 없다.
ALTER TABLE verification
    ADD COLUMN details bytea;
-- 이미 줄인 값이라 다시 줄이지 않는다.
ALTER TABLE verification
    ALTER COLUMN details SET STORAGE EXTERNAL;
