package tieout.connect;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.Objects;
import org.springframework.http.HttpHeaders;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.AuthenticationException;
import org.springframework.security.oauth2.core.OAuth2ErrorCodes;
import org.springframework.security.oauth2.server.authorization.authentication.OAuth2AuthorizationCodeRequestAuthenticationException;
import org.springframework.security.oauth2.server.authorization.authentication.OAuth2AuthorizationCodeRequestAuthenticationToken;
import org.springframework.security.web.authentication.AuthenticationFailureHandler;
import org.springframework.security.web.authentication.AuthenticationSuccessHandler;
import org.springframework.web.util.UriComponentsBuilder;
import org.springframework.web.util.UriUtils;

/**
 * 이용자를 앱으로 돌려보낸다. 다른 서버의 답을 우리 것으로 속이지 못하게 iss를 붙이는 것(RFC 9207)이
 * 원래 있는 것과 다르다.
 */
record ConnectReplies(String issuer) implements AuthenticationSuccessHandler, AuthenticationFailureHandler {

    /** 돌려보낼 주소를 믿을 수 없을 때 보이는 우리 화면. */
    static final String PROBLEM_PAGE = "/connect?error=";

    @Override
    public void onAuthenticationSuccess(HttpServletRequest request, HttpServletResponse response,
            Authentication authentication) {
        var token = (OAuth2AuthorizationCodeRequestAuthenticationToken) authentication;
        reply(response, token, "code", Objects.requireNonNull(token.getAuthorizationCode()).getTokenValue());
    }

    @Override
    public void onAuthenticationFailure(HttpServletRequest request, HttpServletResponse response,
            AuthenticationException exception) {
        if (exception instanceof OAuth2AuthorizationCodeRequestAuthenticationException failure) {
            var asked = failure.getAuthorizationCodeRequestAuthentication();
            // 확인하지 못한 주소이면 비어 있다.
            if (asked != null && asked.getRedirectUri() != null && isSafe(asked.getRedirectUri(), failure)) {
                reply(response, asked, "error", failure.getError().getErrorCode());
                return;
            }
        }
        redirect(response, PROBLEM_PAGE + "request");
    }

    /**
     * 누구나 앱을 만들 수 있어, 묻지도 않고 앱의 사이트로 보내면 우리 주소가 가짜 화면으로 가는 길이 된다
     * (RFC 9700 4.11.2). 이용자가 취소했거나 이용자의 컴퓨터에서 도는 앱일 때만 돌려보낸다.
     */
    private static boolean isSafe(String redirect, OAuth2AuthorizationCodeRequestAuthenticationException failure) {
        return OAuth2ErrorCodes.ACCESS_DENIED.equals(failure.getError().getErrorCode())
                || Apps.isLoopback(URI.create(redirect));
    }

    private void reply(HttpServletResponse response, OAuth2AuthorizationCodeRequestAuthenticationToken request,
            String name, String value) {
        UriComponentsBuilder uri = UriComponentsBuilder.fromUriString(request.getRedirectUri())
                .queryParam(name, encode(value))
                .queryParam("iss", encode(issuer));
        if (request.getState() != null) {
            uri.queryParam("state", encode(request.getState()));
        }
        redirect(response, uri.build(true).toUriString());
    }

    private static String encode(String value) {
        return UriUtils.encode(value, StandardCharsets.UTF_8);
    }

    static void redirect(HttpServletResponse response, String address) {
        response.setStatus(HttpServletResponse.SC_FOUND);
        response.setHeader(HttpHeaders.LOCATION, address);
    }
}
