package tieout.visit;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.Authentication;
import org.springframework.stereotype.Component;
import org.springframework.web.servlet.HandlerInterceptor;
import org.springframework.web.servlet.config.annotation.InterceptorRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;
import tieout.visit.Uses.Use;

/** 하루 한도에 닿아 거절한 요청을 센다. 거절하면 그 요청의 트랜잭션은 되돌리므로 다 끝난 뒤에 따로 적는다. */
@Component
class LimitWatch implements HandlerInterceptor, WebMvcConfigurer {

    private final Uses uses;

    LimitWatch(Uses uses) {
        this.uses = uses;
    }

    @Override
    public void addInterceptors(InterceptorRegistry registry) {
        registry.addInterceptor(this)
                .addPathPatterns("/api/verifications", "/api/verifications/batch", "/api/uploads", "/api/analyses");
    }

    @Override
    public void afterCompletion(HttpServletRequest request, HttpServletResponse response, Object handler,
            Exception error) {
        if (response.getStatus() == HttpStatus.TOO_MANY_REQUESTS.value()) {
            uses.add(request.getUserPrincipal() instanceof Authentication user
                    && user.getPrincipal() instanceof UUID account ? account : null, Use.LIMIT, 1);
        }
    }
}
