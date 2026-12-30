package tieout.admin;

import java.time.Instant;
import java.time.LocalDate;
import java.util.List;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Transactional;
import tieout.Problem;
import tieout.admin.OperatorLog.Action;

/** 공지를 올리고 내리는 일과, 계정을 정지하고 푸는 일. 정지하면 그 계정에 알리는 공지도 함께 올린다. */
@Repository
class AdminNotices {

    static final int PAGE = 50;

    private static final int MAX_DAYS = 366;

    private final JdbcClient jdbc;
    private final OperatorLog log;

    AdminNotices(JdbcClient jdbc, OperatorLog log) {
        this.jdbc = jdbc;
        this.log = log;
    }

    /** GENERAL만 이용자가 닫을 수 있다. */
    enum Kind {
        GENERAL, TERMS, RESTRICTION
    }

    /** account는 그 계정에만 보이는 공지이면 계정 번호, 모두에게 보이면 null. */
    record Notice(long id, String account, Kind kind, String title, String body, String link, Instant shownFrom,
            Instant shownUntil, boolean banner, boolean withdrawn) {
    }

    record Page(List<Notice> items, int total, int size) {
    }

    Page page(int page) {
        List<Notice> items = jdbc.sql("""
                SELECT id, left(account_id::text, 8) AS account, kind, title, body, link, shown_from, shown_until,
                       banner, withdrawn_at IS NOT NULL AS withdrawn
                FROM notice ORDER BY id DESC LIMIT :size OFFSET :offset
                """).param("size", PAGE).param("offset", (long) page * PAGE).query(Notice.class).list();
        return new Page(items, jdbc.sql("SELECT count(*) FROM notice").query(Integer.class).single(), PAGE);
    }

    /** from의 0시부터 until이 끝날 때까지 배너로 띄운다. 한국 시각이다. banner가 아니면 공지사항 화면에만 보인다. */
    @Transactional
    void post(UUID operator, String number, Kind kind, String title, String body, String link, LocalDate from,
            LocalDate until, boolean banner) {
        LocalDate today = jdbc.sql("SELECT (now() AT TIME ZONE 'Asia/Seoul')::date")
                .query(LocalDate.class).single();
        if (until.isBefore(from) || until.isBefore(today) || until.isAfter(today.plusDays(MAX_DAYS))) {
            throw new Problem(HttpStatus.BAD_REQUEST, "끝나는 날은 시작하는 날과 오늘 이후이고 1년 안이어야 합니다.");
        }
        UUID account = number == null ? null : find(number);
        jdbc.sql("""
                INSERT INTO notice (account_id, kind, title, body, link, banner, shown_from, shown_until)
                VALUES (CAST(:account AS uuid), :kind, :title, :body, :link, :banner,
                        CAST(:from AS date)::timestamp AT TIME ZONE 'Asia/Seoul',
                        (CAST(:until AS date) + 1)::timestamp AT TIME ZONE 'Asia/Seoul')
                """)
                .param("account", account).param("kind", kind.name()).param("title", title).param("body", body)
                .param("link", link).param("banner", banner).param("from", from).param("until", until).update();
        log.add(operator, Action.NOTICE_POSTED, account == null ? null : account.toString(), title);
    }

    private UUID find(String number) {
        List<UUID> found = jdbc.sql("SELECT id FROM account WHERE left(id::text, 8) = :number")
                .param("number", number).query(UUID.class).list();
        if (found.size() != 1) {
            throw new Problem(HttpStatus.NOT_FOUND, "그 번호의 계정을 찾을 수 없습니다.");
        }
        return found.get(0);
    }

    @Transactional
    void setWithdrawn(UUID operator, long id, boolean withdrawn) {
        String title = jdbc.sql("""
                UPDATE notice SET withdrawn_at = CASE WHEN :withdrawn THEN now() END WHERE id = :id RETURNING title
                """).param("withdrawn", withdrawn).param("id", id).query(String.class).optional()
                .orElseThrow(() -> new Problem(HttpStatus.NOT_FOUND, "공지를 찾을 수 없습니다."));
        log.add(operator, withdrawn ? Action.NOTICE_WITHDRAWN : Action.NOTICE_RESTORED, String.valueOf(id), title);
    }

    @Transactional
    void setBanner(UUID operator, long id, boolean banner) {
        String title = jdbc.sql("UPDATE notice SET banner = :banner WHERE id = :id AND shown_until > now()"
                + " RETURNING title")
                .param("banner", banner).param("id", id).query(String.class).optional()
                .orElseThrow(() -> new Problem(HttpStatus.NOT_FOUND, "공지가 없거나 배너 기간이 끝났습니다."));
        log.add(operator, banner ? Action.BANNER_ON : Action.BANNER_OFF, String.valueOf(id), title);
    }

    /** 약관 제12조에 따라 까닭, 기간, 이의를 제기하는 방법을 그 계정에 알린다. 이미 정지했으면 기간을 바꾼다. */
    @Transactional
    void suspend(UUID operator, UUID account, int days, String reason) {
        if (jdbc.sql("SELECT id FROM account WHERE id = :id FOR UPDATE").param("id", account)
                .query(UUID.class).optional().isEmpty()) {
            throw new Problem(HttpStatus.NOT_FOUND, "계정을 찾을 수 없습니다.");
        }
        if (jdbc.sql("SELECT 1 FROM operator WHERE account_id = :id").param("id", account)
                .query(Integer.class).optional().isPresent()) {
            throw new Problem(HttpStatus.CONFLICT, "운영자 계정은 정지할 수 없습니다.");
        }
        withdraw(account);
        // 정지를 이어받은 다른 계정과 로그인도 새 기간으로 옮긴다. 풀었다 다시 걸면 그 로그인으로 빠져나간다.
        jdbc.sql("""
                WITH before AS (SELECT suspended_until AS until FROM account
                                WHERE id = :id AND suspended_until > now()),
                     kept AS (UPDATE deleted_usage SET suspended_until = now() + make_interval(days => :days)
                              FROM before WHERE suspended_until = until)
                UPDATE account SET suspended_until = now() + make_interval(days => :days)
                WHERE id = :id OR suspended_until = (SELECT until FROM before)
                """).param("days", days).param("id", account).update();
        jdbc.sql("""
                INSERT INTO notice (account_id, kind, title, body, shown_until)
                SELECT id, 'RESTRICTION', '이용이 정지되었습니다.',
                       '사유: ' || :reason || E'\n기간: '
                       || to_char(suspended_until AT TIME ZONE 'Asia/Seoul', 'YYYY"년" FMMM"월" FMDD"일" HH24:MI')
                       || E'까지\n이의가 있으면 화면 아래의 문의 이메일로 계정 번호와 함께 알려 주세요.',
                       suspended_until
                FROM account WHERE suspended_until = (SELECT suspended_until FROM account WHERE id = :id)
                """).param("reason", reason).param("id", account).update();
        log.add(operator, Action.SUSPENDED, account.toString(), days + "일, " + reason);
    }

    @Transactional
    void unsuspend(UUID operator, UUID account) {
        withdraw(account);
        // 지웠거나 해제한 로그인에 남긴 정지까지 함께 푼다.
        int lifted = jdbc.sql("""
                WITH lifted AS (SELECT suspended_until AS until FROM account
                                WHERE id = :id AND suspended_until > now()),
                     kept AS (UPDATE deleted_usage SET suspended_until = NULL FROM lifted WHERE suspended_until = until)
                UPDATE account SET suspended_until = NULL FROM lifted WHERE suspended_until = until
                """).param("id", account).update();
        if (lifted == 0) {
            throw new Problem(HttpStatus.CONFLICT, "정지된 계정이 아닙니다.");
        }
        log.add(operator, Action.UNSUSPENDED, account.toString(), null);
    }

    /** 끝나는 시각이 같은 것이 한 정지다. 정지를 알린 공지를 내린다. */
    private void withdraw(UUID account) {
        jdbc.sql("""
                UPDATE notice SET withdrawn_at = now()
                WHERE kind = 'RESTRICTION' AND withdrawn_at IS NULL AND account_id IS NOT NULL
                    AND shown_until = (SELECT suspended_until FROM account WHERE id = :id AND suspended_until > now())
                """).param("id", account).update();
    }
}
