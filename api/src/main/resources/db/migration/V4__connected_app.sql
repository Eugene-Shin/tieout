-- 이용자가 자기 계정을 연결한 앱(MCP 클라이언트). 앱이 https 주소에 올려 둔 설명 문서에서 읽는다.
CREATE TABLE connected_app (
    -- 설명 문서의 주소. OAuth의 client_id다.
    id            text PRIMARY KEY,
    -- 앱이 스스로 적은 이름이라 믿지 않는다. 화면에는 주소의 호스트를 함께 보인다.
    name          text NOT NULL,
    redirect_uris text[] NOT NULL,
    fetched_at    timestamptz NOT NULL DEFAULT now()
);

-- Spring Authorization Server가 정한 표(oauth2-authorization-schema.sql)에 created_at을 더했다.
-- 코드와 토큰은 SHA-256 값만 넣는다(HashedAuthorizations).
CREATE TABLE oauth2_authorization (
    id text PRIMARY KEY,
    registered_client_id text NOT NULL,
    principal_name text NOT NULL,
    authorization_grant_type text NOT NULL,
    authorized_scopes text,
    attributes text,
    state text,
    authorization_code_value text,
    authorization_code_issued_at timestamptz,
    authorization_code_expires_at timestamptz,
    authorization_code_metadata text,
    access_token_value text,
    access_token_issued_at timestamptz,
    access_token_expires_at timestamptz,
    access_token_metadata text,
    access_token_type text,
    access_token_scopes text,
    oidc_id_token_value text,
    oidc_id_token_issued_at timestamptz,
    oidc_id_token_expires_at timestamptz,
    oidc_id_token_metadata text,
    refresh_token_value text,
    refresh_token_issued_at timestamptz,
    refresh_token_expires_at timestamptz,
    refresh_token_metadata text,
    user_code_value text,
    user_code_issued_at timestamptz,
    user_code_expires_at timestamptz,
    user_code_metadata text,
    device_code_value text,
    device_code_issued_at timestamptz,
    device_code_expires_at timestamptz,
    device_code_metadata text,
    created_at timestamptz NOT NULL DEFAULT now()
);
-- 이미 바꿔 준 갱신 토큰의 해시. 다시 쓰이면 새어 나간 것이라 그 연결을 끊는다.
CREATE TABLE used_refresh_token (
    hash             text PRIMARY KEY,
    authorization_id text NOT NULL REFERENCES oauth2_authorization ON DELETE CASCADE
);
CREATE INDEX used_refresh_token_authorization ON used_refresh_token (authorization_id);
CREATE INDEX oauth2_authorization_state ON oauth2_authorization (state);
CREATE INDEX oauth2_authorization_code ON oauth2_authorization (authorization_code_value);
CREATE INDEX oauth2_authorization_access ON oauth2_authorization (access_token_value);
CREATE INDEX oauth2_authorization_refresh ON oauth2_authorization (refresh_token_value);
CREATE INDEX oauth2_authorization_account ON oauth2_authorization (principal_name);
