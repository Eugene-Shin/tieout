package tieout.account;

import java.util.List;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

/** 운영자가 화면에 띄우는 알림. 약관 변경은 모두에게, 이용 제한은 그 계정에만 보인다. */
@Repository
class Notices {

    private final JdbcClient jdbc;

    Notices(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    record Notice(long id, String title, String body, String link) {
    }

    /** account는 로그인하지 않았으면 null. */
    List<Notice> shown(UUID account) {
        return jdbc.sql("""
                SELECT id, title, body, link FROM notice
                WHERE (account_id IS NULL OR account_id = CAST(:account AS uuid))
                    AND now() BETWEEN shown_from AND shown_until
                ORDER BY id
                """)
                .param("account", account)
                .query(Notice.class)
                .list();
    }
}
