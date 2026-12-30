package tieout.account;

import java.time.Instant;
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

    /** 닫을 수 있는 것은 일반 공지뿐이다. 약관 변경과 이용 제한은 닫지 못한다. */
    record Notice(long id, String title, String body, String link, boolean closable) {
    }

    /** kind는 GENERAL, TERMS, RESTRICTION. */
    record Past(long id, String kind, String title, String body, String link, Instant shownFrom) {
    }

    /** 지금 배너로 띄울 것. 닫을 수 없는 것부터, 그다음은 새것부터. account는 로그인하지 않았으면 null. */
    List<Notice> shown(UUID account) {
        return jdbc.sql("""
                SELECT id, title, body, link, kind = 'GENERAL' AS closable FROM notice
                WHERE (account_id IS NULL OR account_id = CAST(:account AS uuid)) AND withdrawn_at IS NULL AND banner
                    AND now() BETWEEN shown_from AND shown_until
                ORDER BY closable, shown_from DESC, id DESC
                """)
                .param("account", account)
                .query(Notice.class)
                .list();
    }

    /** 지난 것까지 새것부터. 한 계정에 보낸 것은 그 계정에만 보인다. */
    List<Past> all(UUID account) {
        return jdbc.sql("""
                SELECT id, kind, title, body, link, shown_from FROM notice
                WHERE (account_id IS NULL OR account_id = CAST(:account AS uuid)) AND withdrawn_at IS NULL
                    AND shown_from <= now()
                ORDER BY shown_from DESC, id DESC LIMIT 100
                """)
                .param("account", account)
                .query(Past.class)
                .list();
    }
}
