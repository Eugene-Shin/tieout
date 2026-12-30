package tieout.account;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpSession;
import java.io.Serializable;
import java.time.Duration;
import java.time.Instant;
import java.util.Optional;
import java.util.UUID;
import java.util.regex.Pattern;
import org.springframework.security.core.context.SecurityContextHolder;

/**
 * 로그인 서비스에 다녀오는 동안 세션에 두는 값.
 *
 * @param next 로그인한 뒤 돌아갈 화면
 * @param connect 새 로그인을 계정에 연결하려는 것인지. 화면에서 연결을 고른 때만 참이다.
 * @param account 시작할 때 로그인해 있던 계정
 */
record LoginAttempt(String next, boolean connect, UUID account) implements Serializable {

    static final String HOME = "/";

    private static final long serialVersionUID = 1L;
    private static final String KEY = "login.attempt";
    private static final String PENDING_KEY = "login.pending";
    private static final Duration PENDING_KEPT = Duration.ofMinutes(10);

    /** 우리 화면의 경로만. 앱을 연결하러 왔으면 그 요청이 통째로 붙어 길다. //나 /\로 시작하면 브라우저가 다른 사이트로 읽는다. */
    private static final Pattern PATH = Pattern.compile("/(?![/\\\\])[^\\\\\\p{Cntrl}]{0,2000}");

    /** 처음 보는 로그인. 새 계정을 만들지, 쓰던 계정에 연결할지 고를 때까지 둔다. */
    private record Pending(Identity identity, Instant expires) implements Serializable {

        private static final long serialVersionUID = 1L;
    }

    static void start(HttpServletRequest request) {
        String next = request.getParameter("next");
        UUID account = signedIn();
        request.getSession().setAttribute(KEY, new LoginAttempt(
                next != null && PATH.matcher(next).matches() ? next : HOME,
                request.getParameterMap().containsKey("connect"), account));
    }

    /** 지금 심사용 계정으로 들어와 있는지. */
    static boolean isReviewer() {
        return ReviewLogin.ACCOUNT.equals(signedIn());
    }

    private static UUID signedIn() {
        return SecurityContextHolder.getContext().getAuthentication() instanceof AccountAuthentication current
                ? current.getPrincipal()
                : null;
    }

    static LoginAttempt finish(HttpServletRequest request) {
        HttpSession session = request.getSession();
        LoginAttempt attempt = (LoginAttempt) session.getAttribute(KEY);
        session.removeAttribute(KEY);
        return attempt == null ? new LoginAttempt(HOME, false, null) : attempt;
    }

    static void setPending(HttpServletRequest request, Identity identity) {
        request.getSession().setAttribute(PENDING_KEY, new Pending(identity, Instant.now().plus(PENDING_KEPT)));
    }

    static Optional<Identity> pending(HttpServletRequest request) {
        HttpSession session = request.getSession(false);
        return session != null && session.getAttribute(PENDING_KEY) instanceof Pending pending
                && Instant.now().isBefore(pending.expires())
                ? Optional.of(pending.identity())
                : Optional.empty();
    }

    static void clearPending(HttpServletRequest request) {
        request.getSession().removeAttribute(PENDING_KEY);
    }
}
