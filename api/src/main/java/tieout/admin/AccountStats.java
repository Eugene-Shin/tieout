package tieout.admin;

import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Transactional;
import tieout.admin.OperatorLog.Action;

/** 계정마다 얼마나 썼는지. 어느 회사의 공시를 검증했는지는 보이지 않는다. */
@Repository
class AccountStats {

    static final int PAGE = 50;

    private final JdbcClient jdbc;
    private final OperatorLog log;

    AccountStats(JdbcClient jdbc, OperatorLog log) {
        this.jdbc = jdbc;
        this.log = log;
    }

    /**
     * @param number 계정 화면에 보이는 번호
     * @param lastAt 마지막으로 쓴 날. 시각까지 보이면 실패한 작업의 시각과 맞춰 볼 수 있다
     * @param verifications 맡긴 검증. 공시 전 파일은 files에 따로 있다
     * @param analyses 모델을 부른 AI 분석. 저장된 결과를 다시 연 것은 뺀다
     * @param views 결과에서 대조표, 일치 목록, 검증 불가를 연 수
     * @param suspendedUntil 정지가 끝나는 때. 정지하지 않았으면 null
     * @param limits 하루 한도에 닿아 거절된 수
     */
    record Account(UUID id, String number, Instant createdAt, Instant lastAt, int verifications, int analyses,
            int files, int downloads, int views, int limits, Instant suspendedUntil) {
    }

    record Page(List<Account> items, int total, int size) {
    }

    /** number는 계정 번호의 앞부분. 비어 있으면 모두. 마지막으로 쓴 것부터. */
    @Transactional
    Page page(UUID operator, String number, int page) {
        log.add(operator, Action.ACCOUNTS_SEEN, null,
                (number.isEmpty() ? "" : number + " 검색, ") + (page + 1) + "쪽");
        List<Account> items = jdbc.sql("""
                SELECT a.id, left(a.id::text, 8) AS number, a.created_at,
                       date_trunc('day', greatest(a.created_at, r.last_at, u.last_at), 'Asia/Seoul') AS last_at,
                       r.verifications, r.analyses, u.files, u.downloads, u.views, u.limits,
                       CASE WHEN a.suspended_until > now() THEN a.suspended_until END AS suspended_until
                FROM account a
                CROSS JOIN LATERAL (
                    SELECT count(*) AS verifications, count(*) FILTER (WHERE model_used) AS analyses,
                           max(created_at) AS last_at
                    FROM request WHERE account_id = a.id) r
                CROSS JOIN LATERAL (
                    SELECT coalesce(sum(count) FILTER (WHERE name = 'FILE'), 0) AS files,
                           coalesce(sum(count) FILTER (WHERE name = 'EXCEL'), 0) AS downloads,
                           coalesce(sum(count) FILTER (WHERE name IN ('MATRIX', 'CONSISTENT', 'UNVERIFIABLE')), 0)
                               AS views,
                           coalesce(sum(count) FILTER (WHERE name = 'LIMIT'), 0) AS limits,
                           max(last_at) AS last_at
                    FROM account_use WHERE account_id = a.id) u
                WHERE starts_with(a.id::text, :number)
                ORDER BY last_at DESC, a.id LIMIT :size OFFSET :offset
                """)
                .param("number", number).param("size", PAGE).param("offset", (long) page * PAGE)
                .query(Account.class).list();
        int total = jdbc.sql("SELECT count(*) FROM account WHERE starts_with(id::text, :number)")
                .param("number", number).query(Integer.class).single();
        return new Page(items, total, PAGE);
    }
}
