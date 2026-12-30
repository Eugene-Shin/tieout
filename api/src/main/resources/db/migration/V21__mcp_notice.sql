-- 외부 AI 연결이 열린 것을 한 달 동안 알린다. 운영 화면에서 내릴 수 있다.
INSERT INTO notice (kind, title, body, link, shown_until) VALUES (
    'GENERAL',
    '외부 AI 연결(MCP) 시작',
    'Claude 등 외부 AI 서비스에서 대화로 공시 검증을 요청하고 결과를 볼 수 있습니다. '
        || '사용하는 외부 AI 서비스의 커넥터 설정에 https://tieout.kr/mcp 를 추가하고 Tieout에 로그인하면 연결됩니다. '
        || '연결한 서비스는 계정 화면에서 언제든지 해제할 수 있습니다.',
    '/account',
    now() + interval '30 days'
);
