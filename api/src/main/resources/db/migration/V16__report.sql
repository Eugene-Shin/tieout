-- 이용자가 이상하다고 알린 판정. 누가 알렸는지는 적지 않는다. 1년 뒤에 지운다(Reports).
CREATE TABLE report (
    id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- 접속 기록의 시각과 맞춰 누구인지 알아내지 못하게 날까지만 적는다.
    at       timestamptz NOT NULL DEFAULT date_trunc('day', now(), 'Asia/Seoul'),
    -- 공시 전 파일의 결과이면 비어 있다.
    rcept_no text,
    -- 결과 전체를 알렸으면 규칙, 판정, 항목이 모두 비어 있다.
    rule     text,
    verdict  text,
    -- 지적한 항목의 이름과 자리. 공시 전 파일이면 적지 않는다.
    item     text,
    note     text NOT NULL,
    -- 운영자가 확인을 마친 때.
    done_at  timestamptz,
    CHECK (rcept_no IS NOT NULL OR item IS NULL)
);
CREATE INDEX report_at ON report (at);
