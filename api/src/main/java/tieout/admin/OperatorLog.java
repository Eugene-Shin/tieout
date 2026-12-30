package tieout.admin;

import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Repository;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

/** 운영자가 언제 무엇을 했는지. 화면에서는 고치거나 지울 수 없다. */
@Repository
class OperatorLog {

    static final int PAGE = 50;

    /** 화면(web/src/app/admin)에 이름이 있다. GRANT와 REVOKE는 operator.sh가 적는다. */
    enum Action {
        CODE_ENTERED, CODE_FAILED, ADDRESSES_SEEN, ACCOUNTS_SEEN, FAILURES_SEEN,
        NOTICE_POSTED, NOTICE_WITHDRAWN, NOTICE_RESTORED, BANNER_ON, BANNER_OFF, SUSPENDED, UNSUSPENDED,
        REPORT_DONE, REPORT_REOPENED, RETRIED, SETTINGS_CHANGED
    }

    private final JdbcClient jdbc;

    OperatorLog(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    /** operator는 계정 번호의 앞부분. 서버에서 한 일이면 null이다. */
    record Entry(Instant at, String operator, String address, String action, String target, String detail) {
    }

    record Page(List<Entry> items, int total, int size) {
    }

    /** 한 일과 같은 트랜잭션에서 부른다. 적지 못하면 한 일도 되돌린다. */
    void add(UUID operator, Action action, String target, String detail) {
        String address = ((ServletRequestAttributes) RequestContextHolder.currentRequestAttributes())
                .getRequest().getRemoteAddr();
        jdbc.sql("""
                INSERT INTO operator_log (account_id, address, action, target, detail)
                VALUES (:operator, CAST(:address AS inet), :action, :target, :detail)
                """)
                .param("operator", operator)
                .param("address", address)
                .param("action", action.name())
                .param("target", target)
                .param("detail", detail)
                .update();
    }

    Page page(int page) {
        List<Entry> items = jdbc.sql("""
                SELECT at, left(account_id::text, 8) AS operator, host(address) AS address, action, target, detail
                FROM operator_log ORDER BY id DESC LIMIT :size OFFSET :offset
                """)
                .param("size", PAGE)
                .param("offset", (long) page * PAGE)
                .query(Entry.class)
                .list();
        int total = jdbc.sql("SELECT count(*) FROM operator_log").query(Integer.class).single();
        return new Page(items, total, PAGE);
    }

    /** 권한을 준 기록은 3년을 둔다(개인정보의 안전성 확보조치 기준 제5조). 나머지도 함께 둔다. */
    @Scheduled(cron = "0 20 0 * * *", zone = "Asia/Seoul")
    void forgetOld() {
        jdbc.sql("DELETE FROM operator_log WHERE at < now() - interval '3 years'").update();
    }
}
