package tieout.connect;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.filter.OncePerRequestFilter;
import tieout.account.AccountAuthentication;
import tieout.connect.Apps.UnknownApp;

/** 앱이 이용자를 보낸 첫 요청. 로그인부터 하게 하고, 그 뒤에 앱의 설명 문서를 읽는다. */
final class ConnectEntry extends OncePerRequestFilter {

    private static final Logger LOG = LoggerFactory.getLogger(ConnectEntry.class);

    private final Apps apps;

    ConnectEntry(Apps apps) {
        this.apps = apps;
    }

    @Override
    protected boolean shouldNotFilter(HttpServletRequest request) {
        return !request.getRequestURI().equals(ConnectConfig.AUTHORIZE);
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        String query = request.getQueryString();
        if (!(SecurityContextHolder.getContext().getAuthentication() instanceof AccountAuthentication account)) {
            String here = ConnectConfig.AUTHORIZE + (query == null ? "" : "?" + query);
            ConnectReplies.redirect(response, "/login?next=" + URLEncoder.encode(here, StandardCharsets.UTF_8));
            return;
        }
        if ("GET".equals(request.getMethod())) {
            try {
                apps.load(account.getPrincipal(), request.getParameter("client_id"));
            } catch (UnknownApp e) {
                LOG.info("앱을 확인하지 못함: {}", e.getMessage());
                ConnectReplies.redirect(response, ConnectReplies.PROBLEM_PAGE + "app");
                return;
            }
        }
        chain.doFilter(request, response);
    }
}
