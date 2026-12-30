package tieout.upload;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.Semaphore;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;
import tieout.usage.VisitorUsage;

/**
 * 파일을 한꺼번에 받는 수를 묶는다. 파일은 디스크에 쓰지 않고 메모리에 두므로 많이 받으면 서버가 멈춘다.
 *
 * <p>CSRF 확인도 본문을 읽을 수 있어 맨 앞에 둔다. 어느 주소로 오든 파일이 든 요청은 센다.
 */
@Component
@Order(Ordered.HIGHEST_PRECEDENCE)
class UploadGate extends OncePerRequestFilter {

    /** 한 건이 메모리를 120MB까지 쓴다(compose.yaml의 api 메모리). */
    private static final int AT_ONCE = 4;
    /** 본문을 천천히 보내는 한 사람이 자리를 모두 차지하지 못하게 한다. */
    private static final int AT_ONCE_FROM_ONE = 2;

    private final Semaphore places = new Semaphore(AT_ONCE);
    private final Map<String, Integer> addresses = new HashMap<>();

    @Override
    protected boolean shouldNotFilter(HttpServletRequest request) {
        String type = request.getContentType();
        return type == null || !type.toLowerCase(Locale.ROOT).startsWith("multipart/");
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        String address = VisitorUsage.network(request.getRemoteAddr());
        if (!enter(address)) {
            response.setStatus(HttpStatus.SERVICE_UNAVAILABLE.value());
            response.setContentType(MediaType.APPLICATION_PROBLEM_JSON_VALUE);
            response.setCharacterEncoding(StandardCharsets.UTF_8);
            response.getWriter().write(
                    "{\"status\":503,\"detail\":\"지금 파일을 올리는 사람이 많습니다. 잠시 뒤 다시 시도해 주세요.\"}");
            return;
        }
        try {
            chain.doFilter(request, response);
        } finally {
            leave(address);
        }
    }

    private synchronized boolean enter(String address) {
        if (addresses.getOrDefault(address, 0) >= AT_ONCE_FROM_ONE || !places.tryAcquire()) {
            return false;
        }
        addresses.merge(address, 1, Integer::sum);
        return true;
    }

    private synchronized void leave(String address) {
        places.release();
        addresses.computeIfPresent(address, (key, count) -> count > 1 ? count - 1 : null);
    }
}
