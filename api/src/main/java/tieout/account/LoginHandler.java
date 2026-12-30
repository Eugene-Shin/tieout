package tieout.account;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.Optional;
import java.util.UUID;
import org.springframework.http.HttpHeaders;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.AuthenticationException;
import org.springframework.security.core.context.SecurityContext;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.oauth2.client.OAuth2AuthorizedClient;
import org.springframework.security.oauth2.client.web.OAuth2AuthorizedClientRepository;
import org.springframework.security.oauth2.core.OAuth2AuthenticationException;
import org.springframework.security.oauth2.core.OAuth2RefreshToken;
import org.springframework.security.web.authentication.AuthenticationFailureHandler;
import org.springframework.security.web.authentication.AuthenticationSuccessHandler;
import org.springframework.security.web.context.HttpSessionSecurityContextRepository;
import org.springframework.stereotype.Component;

/**
 * 로그인 서비스에서 돌아온 뒤의 일. 처음 보는 로그인으로 계정을 바로 만들지 않고, 새 계정인지 쓰던 계정에
 * 연결할 것인지 이용자가 고르게 한다. 이메일이 같다고 계정을 합치지 않는다.
 *
 * <p>로그인 서비스가 준 토큰은 이 요청 안에서만 들고 있다가 갱신 토큰만 암호화해 저장한다.
 */
@Component
public class LoginHandler implements AuthenticationSuccessHandler, AuthenticationFailureHandler,
        OAuth2AuthorizedClientRepository {

    private static final String CLIENT = LoginHandler.class.getName() + ".client";

    private final Accounts accounts;
    private final Secrets secrets;
    private final HttpSessionSecurityContextRepository contexts = new HttpSessionSecurityContextRepository();

    LoginHandler(Accounts accounts, Secrets secrets) {
        this.accounts = accounts;
        this.secrets = secrets;
    }

    @Override
    public void onAuthenticationSuccess(HttpServletRequest request, HttpServletResponse response,
            Authentication authentication) {
        // 고르기 전에는 로그인한 것이 아니다. 로그인 서비스의 정보가 세션에 남지 않게 먼저 비운다.
        signOut(request, response);
        LoginAttempt attempt = LoginAttempt.finish(request);
        Identity identity = identity(request, authentication);
        Optional<UUID> known = accounts.find(identity);
        redirect(response, known.isPresent()
                ? enter(request, response, attempt, identity, known.get())
                : meet(request, response, attempt, identity));
    }

    /** 계정이 있는 로그인. */
    private String enter(HttpServletRequest request, HttpServletResponse response, LoginAttempt attempt,
            Identity identity, UUID account) {
        accounts.refresh(account, identity);
        if (attempt.connect() && attempt.account() != null && !attempt.account().equals(account)) {
            signIn(request, response, attempt.account());
            return "/account?error=taken";
        }
        Optional<Identity> pending = LoginAttempt.pending(request);
        LoginAttempt.clearPending(request);
        signIn(request, response, account);
        if (attempt.connect() && pending.isPresent() && !accounts.connect(account, pending.get())) {
            return "/account?error=duplicate";
        }
        return attempt.next();
    }

    /** 처음 보는 로그인. */
    private String meet(HttpServletRequest request, HttpServletResponse response, LoginAttempt attempt,
            Identity identity) {
        if (attempt.connect() && attempt.account() != null) {
            signIn(request, response, attempt.account());
            return accounts.connect(attempt.account(), identity) ? attempt.next() : "/account?error=duplicate";
        }
        LoginAttempt.setPending(request, identity);
        return loginPage(attempt);
    }

    private static String loginPage(LoginAttempt attempt) {
        return "/login?next=" + URLEncoder.encode(attempt.next(), StandardCharsets.UTF_8);
    }

    @Override
    public void onAuthenticationFailure(HttpServletRequest request, HttpServletResponse response,
            AuthenticationException exception) {
        LoginAttempt attempt = LoginAttempt.finish(request);
        boolean cancelled = exception instanceof OAuth2AuthenticationException failure
                && "access_denied".equals(failure.getError().getErrorCode());
        if (attempt.connect() && attempt.account() != null) {
            redirect(response, cancelled ? "/account" : "/account?error=failed");
            return;
        }
        // 가려던 곳을 잊지 않는다.
        redirect(response, loginPage(attempt) + (cancelled ? "" : "&error=failed"));
    }

    void signIn(HttpServletRequest request, HttpServletResponse response, UUID account) {
        SecurityContext context = SecurityContextHolder.createEmptyContext();
        context.setAuthentication(new AccountAuthentication(account));
        SecurityContextHolder.setContext(context);
        contexts.saveContext(context, request, response);
    }

    private void signOut(HttpServletRequest request, HttpServletResponse response) {
        SecurityContextHolder.clearContext();
        contexts.saveContext(SecurityContextHolder.createEmptyContext(), request, response);
    }

    private Identity identity(HttpServletRequest request, Authentication authentication) {
        OAuth2AuthorizedClient client = (OAuth2AuthorizedClient) request.getAttribute(CLIENT);
        OAuth2RefreshToken refreshToken = client.getRefreshToken();
        return new Identity(Provider.of(client.getClientRegistration()), authentication.getName(),
                secrets.encrypt(refreshToken == null ? null : refreshToken.getTokenValue()));
    }

    private static void redirect(HttpServletResponse response, String path) {
        response.setStatus(HttpServletResponse.SC_FOUND);
        response.setHeader(HttpHeaders.LOCATION, path);
    }

    // ── 토큰을 요청에만 둔다 ─────────────────────────────

    @Override
    public void saveAuthorizedClient(OAuth2AuthorizedClient client, Authentication principal,
            HttpServletRequest request, HttpServletResponse response) {
        request.setAttribute(CLIENT, client);
    }

    @Override
    public <T extends OAuth2AuthorizedClient> T loadAuthorizedClient(String registrationId, Authentication principal,
            HttpServletRequest request) {
        return null;
    }

    @Override
    public void removeAuthorizedClient(String registrationId, Authentication principal, HttpServletRequest request,
            HttpServletResponse response) {
        request.removeAttribute(CLIENT);
    }
}
