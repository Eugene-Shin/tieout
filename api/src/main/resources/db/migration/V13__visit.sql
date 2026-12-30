-- 화면을 열 때마다 한 줄. 3개월 뒤에 지운다(Visits).
CREATE TABLE visit (
    at       timestamptz NOT NULL DEFAULT now(),
    address  inet NOT NULL,
    -- 브라우저 정보(User-Agent)의 해시. 한 주소를 여러 사람이 쓰는 회사에서 방문자를 나눠 센다.
    browser  bytea NOT NULL,
    -- 화면의 첫 부분. 접수번호나 검색어는 적지 않는다.
    screen   text NOT NULL,
    -- 다른 사이트에서 왔으면 그 사이트의 이름만. 주소 전체는 적지 않는다.
    referrer text,
    -- 홍보 링크에 붙인 utm_source, utm_medium, utm_campaign.
    source   text,
    medium   text,
    campaign text,
    is_phone boolean NOT NULL,
    -- 두 글자 나라 이름. 서버에 둔 목록에서 찾고, 없으면 비어 있다.
    country  text
);
CREATE INDEX visit_at ON visit (at);
