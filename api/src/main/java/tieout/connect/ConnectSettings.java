package tieout.connect;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/** 앱에 알리는 우리 주소. 요청의 Host 머리글은 믿지 않는다. */
@Component
public record ConnectSettings(@Value("${tieout.login.base-url}") String issuer) {

    /** 앱이 연결하는 MCP 서버의 주소. 우리가 준 토큰은 여기서만 쓸 수 있다. */
    public String resource() {
        return issuer + "/mcp";
    }

    /**
     * 연결하거나 권한을 더 받아야 한다고 답할 때 붙이는 WWW-Authenticate.
     *
     * @param error invalid_token 또는 insufficient_scope
     */
    public String challenge(String error, String scope) {
        return "Bearer error=\"" + error + "\", resource_metadata=\"" + issuer
                + "/.well-known/oauth-protected-resource/mcp\", scope=\"" + scope + "\"";
    }
}
