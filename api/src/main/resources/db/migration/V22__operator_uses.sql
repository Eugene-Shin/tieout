-- 워커가 운영자의 요청을 통계에서 빼려고 본다.
GRANT SELECT (account_id) ON operator TO ${worker};
