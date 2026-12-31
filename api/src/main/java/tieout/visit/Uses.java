package tieout.visit;

import jakarta.servlet.http.HttpServletRequest;
import java.util.Set;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DataAccessException;
import org.springframework.http.HttpHeaders;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

/** 어떤 기능을 얼마나 쓰는지. 무엇을 검증했는지, 올린 파일이 무엇인지는 적지 않는다. */
@Repository
public class Uses {

    /** 이름은 운영 화면(web/src/components/admin)에 있다. 워커(worker/service)도 더한다. */
    public enum Use {
        SIGN_UP, VERIFY, BATCH, AI, FILE, FILE_AI, LIMIT,
        // 외부 AI 연결로 맡긴 공시와, 외부 AI가 준 링크로 올린 파일.
        MCP, MCP_FILE,
        // 아래는 브라우저 안에서 일어나 화면이 알린다.
        EXCEL, MATRIX, CONSISTENT, UNVERIFIABLE, SUGGESTION
    }

    static final Set<Use> ON_SCREEN =
            Set.of(Use.EXCEL, Use.MATRIX, Use.CONSISTENT, Use.UNVERIFIABLE, Use.SUGGESTION);
    /** 계정마다의 수를 request에서 세는 것. */
    private static final Set<Use> IN_REQUESTS = Set.of(Use.VERIFY, Use.BATCH, Use.MCP, Use.AI, Use.SIGN_UP);

    private static final Logger LOG = LoggerFactory.getLogger(Uses.class);

    private final JdbcClient jdbc;
    private final Visits visits;

    Uses(JdbcClient jdbc, Visits visits) {
        this.jdbc = jdbc;
        this.visits = visits;
    }

    /** account는 로그인하지 않았으면 null. 운영자가 쓴 것은 그 계정의 수에만 더한다. */
    public void add(UUID account, Use use, int count) {
        if (!isOperator(account)) {
            jdbc.sql("""
                    INSERT INTO daily_count VALUES ((now() AT TIME ZONE 'Asia/Seoul')::date, :name, :count)
                    ON CONFLICT (day, name) DO UPDATE SET count = daily_count.count + excluded.count
                    """).param("name", use.name()).param("count", count).update();
        }
        if (account != null && !IN_REQUESTS.contains(use)) {
            // 그사이 지운 계정이면 적지 않는다.
            jdbc.sql("""
                    INSERT INTO account_use SELECT id, :name, :count, now() FROM account WHERE id = :account
                    ON CONFLICT (account_id, name) DO UPDATE
                        SET count = account_use.count + excluded.count, last_at = excluded.last_at
                    """).param("name", use.name()).param("count", count).param("account", account).update();
        }
    }

    /** 검증을 맡겼다. withModel은 AI 분석까지 맡겼는지. */
    public void verified(HttpServletRequest request, UUID account, Use use, int count, boolean withModel) {
        keep(() -> {
            add(account, use, count);
            step(request, account, "VERIFY");
        });
        if (withModel) {
            analyzed(request, account, Use.AI, count);
        }
    }

    /** 외부 AI가 검증을 맡겼다. 이용자의 브라우저에서 온 요청이 아니라 방문과 잇지 않는다. */
    public void verifiedByApp(UUID account, boolean withModel) {
        keep(() -> {
            add(account, Use.MCP, 1);
            if (withModel) {
                add(account, Use.AI, 1);
            }
        });
    }

    public void analyzed(HttpServletRequest request, UUID account, Use use, int count) {
        keep(() -> {
            add(account, use, count);
            step(request, account, "AI");
        });
    }

    /** 세지 못했다고 이미 끝난 검증까지 실패로 답하지 않는다. */
    private static void keep(Runnable counting) {
        try {
            counting.run();
        } catch (DataAccessException e) {
            LOG.warn("이용 수를 적지 못함: {}", e.getClass().getSimpleName());
        }
    }

    private void step(HttpServletRequest request, UUID account, String step) {
        if (!isOperator(account)) {
            visits.addStep(request.getRemoteAddr(), request.getHeader(HttpHeaders.USER_AGENT), account, step);
        }
    }

    private boolean isOperator(UUID account) {
        return account != null && jdbc.sql("SELECT 1 FROM operator WHERE account_id = :account")
                .param("account", account).query(Integer.class).optional().isPresent();
    }
}
