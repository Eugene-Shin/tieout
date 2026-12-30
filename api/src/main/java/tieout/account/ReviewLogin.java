package tieout.account;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.time.Duration;
import java.util.HexFormat;
import java.util.UUID;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import tieout.Problem;
import tieout.usage.AddressLimit;

/**
 * 외부 AI 서비스의 커넥터 심사자가 비밀번호로 들어오는 길. 심사할 때만 열고, 권한이 보통인 계정 하나로만 들어온다.
 * 소셜 로그인은 심사자가 모르는 휴대폰으로 인증번호를 보낼 수 있어 쓰지 못한다.
 */
@RestController
final class ReviewLogin {

    static final UUID ACCOUNT = UUID.fromString("5e71e700-0000-4000-8000-000000000001");
    static final int TRIES = 10;

    private final byte[] hash;
    private final Accounts accounts;
    private final LoginHandler handler;
    private final Exits exits;
    private final AddressLimit limit = new AddressLimit(TRIES, Duration.ofMinutes(10));

    /** hash는 비밀번호의 SHA-256(16진수). 사람이 정하지 않고 무작위로 만든 긴 비밀번호라 느린 해시는 쓰지 않는다. 비어 있으면 닫는다. */
    ReviewLogin(@Value("${tieout.review-hash}") String hash, Accounts accounts, LoginHandler handler, Exits exits) {
        this.hash = HexFormat.of().parseHex(hash.strip());
        this.accounts = accounts;
        this.handler = handler;
        this.exits = exits;
        if (isOpen() && this.hash.length != sha256("").length) {
            throw new IllegalStateException("TIEOUT_REVIEW_HASH는 SHA-256을 16진수로 적은 값이어야 한다");
        }
    }

    record Entry(String password) {
    }

    private boolean isOpen() {
        return hash.length > 0;
    }

    /** 닫은 뒤에는 심사 때 열어 둔 브라우저와 연결한 앱도 끊는다. */
    @EventListener(ApplicationReadyEvent.class)
    void endWhenClosed() {
        if (!isOpen()) {
            exits.cut(ACCOUNT, null);
        }
    }

    @GetMapping("/api/review")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void check() {
        if (!isOpen()) {
            throw new Problem(HttpStatus.NOT_FOUND, "화면을 찾을 수 없습니다.");
        }
    }

    @PostMapping("/api/review")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void enter(@RequestBody Entry entry, HttpServletRequest request, HttpServletResponse response) {
        check();
        if (!limit.take(request.getRemoteAddr())) {
            throw new Problem(HttpStatus.TOO_MANY_REQUESTS, "Too many attempts. Try again in 10 minutes.");
        }
        if (entry.password() == null || !MessageDigest.isEqual(hash, sha256(entry.password().strip()))) {
            throw new Problem(HttpStatus.UNAUTHORIZED, "The password is not correct.");
        }
        synchronized (limit) {
            // 처음 들어오는 요청이 겹쳐도 계정을 한 번만 만든다. API 서버는 한 대다.
            accounts.openForReview(ACCOUNT);
        }
        LoginAttempt.clearPending(request);
        request.changeSessionId();
        handler.signIn(request, response, ACCOUNT);
    }

    private static byte[] sha256(String text) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8));
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException(e);
        }
    }
}
