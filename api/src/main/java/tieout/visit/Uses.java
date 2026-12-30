package tieout.visit;

import jakarta.servlet.http.HttpServletRequest;
import java.util.Set;
import java.util.UUID;
import org.springframework.http.HttpHeaders;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

/** 어떤 기능을 얼마나 쓰는지. 무엇을 검증했는지, 올린 파일이 무엇인지는 적지 않는다. */
@Repository
public class Uses {

    /** 이름은 운영 화면(web/src/components/admin)에 있다. 워커는 VERIFY_DONE, VERIFY_FAILED, AI_DONE, AI_FAILED를 더한다. */
    public enum Use {
        SIGN_UP, VERIFY, BATCH, AI, FILE, FILE_AI, LIMIT,
        // 아래는 브라우저 안에서 일어나 화면이 알린다.
        EXCEL, MATRIX, CONSISTENT, UNVERIFIABLE, SUGGESTION
    }

    static final Set<Use> ON_SCREEN =
            Set.of(Use.EXCEL, Use.MATRIX, Use.CONSISTENT, Use.UNVERIFIABLE, Use.SUGGESTION);
    /** 계정마다의 수를 request에서 세는 것. */
    private static final Set<Use> IN_REQUESTS = Set.of(Use.VERIFY, Use.BATCH, Use.AI, Use.SIGN_UP);

    private final JdbcClient jdbc;
    private final Visits visits;

    Uses(JdbcClient jdbc, Visits visits) {
        this.jdbc = jdbc;
        this.visits = visits;
    }

    /** account는 로그인하지 않았으면 null. */
    public void add(UUID account, Use use, int count) {
        jdbc.sql("""
                INSERT INTO daily_count VALUES ((now() AT TIME ZONE 'Asia/Seoul')::date, :name, :count)
                ON CONFLICT (day, name) DO UPDATE SET count = daily_count.count + excluded.count
                """).param("name", use.name()).param("count", count).update();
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
        add(account, use, count);
        step(request, "VERIFY");
        if (withModel) {
            analyzed(request, account, Use.AI, count);
        }
    }

    public void analyzed(HttpServletRequest request, UUID account, Use use, int count) {
        add(account, use, count);
        step(request, "AI");
    }

    private void step(HttpServletRequest request, String step) {
        visits.addStep(request.getRemoteAddr(), request.getHeader(HttpHeaders.USER_AGENT), step);
    }
}
