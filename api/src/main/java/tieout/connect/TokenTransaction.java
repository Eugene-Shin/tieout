package tieout.connect;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.support.DefaultTransactionDefinition;
import org.springframework.web.filter.OncePerRequestFilter;
import org.springframework.web.util.ContentCachingResponseWrapper;

/** 토큰을 확인하고 새것을 저장하기까지를 한 트랜잭션으로 묶는다. 답은 저장이 끝난 뒤에 보낸다. */
final class TokenTransaction extends OncePerRequestFilter {

    private final PlatformTransactionManager transactions;

    TokenTransaction(PlatformTransactionManager transactions) {
        this.transactions = transactions;
    }

    @Override
    protected boolean shouldNotFilter(HttpServletRequest request) {
        return !request.getRequestURI().equals(ConnectConfig.TOKEN);
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        ContentCachingResponseWrapper held = new ContentCachingResponseWrapper(response);
        TransactionStatus transaction = transactions.getTransaction(new DefaultTransactionDefinition());
        boolean done = false;
        try {
            chain.doFilter(request, held);
            done = true;
        } finally {
            if (!done) {
                transactions.rollback(transaction);
            }
        }
        transactions.commit(transaction);
        held.copyBodyToResponse();
    }
}
