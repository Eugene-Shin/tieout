-- 약관을 어긴 계정의 이용 정지. 운영자가 직접 넣는다(docs/service.md). 비어 있거나 지났으면 정지가 아니다.
ALTER TABLE account ADD COLUMN suspended_until timestamptz;
-- 지우고 다시 가입해 정지를 피하지 못하게 정지가 끝날 때까지 둔다.
ALTER TABLE deleted_usage ADD COLUMN suspended_until timestamptz;
