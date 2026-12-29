package tieout.verification;

import java.time.Duration;
import java.time.Instant;
import java.util.Optional;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Repository;
import tieout.company.Companies.Company;

/** 검증 요청(대기열)과 결과. 상태를 바꾸는 것은 워커다. */
@Repository
class Requests {

    /** 로그인하지 않은 요청을 남겨 두는 기간. 결과는 공시별로 따로 남는다. */
    private static final Duration ANONYMOUS_KEPT = Duration.ofDays(7);

    private static final String SELECT = """
            SELECT r.id, coalesce(f.company, r.company) AS company, f.title, r.year, r.report, r.rcept_no,
                   r.with_model, r.stage, r.state, r.step, r.failure, r.model_failure,
                   v.issues, v.errors, v.unverifiable, v.model, r.created_at
            FROM request r
            LEFT JOIN filing f USING (rcept_no)
            LEFT JOIN verification v ON v.id = r.verification_id
            """;

    private final JdbcClient jdbc;

    Requests(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    /** issues부터 model까지는 결과가 나온 뒤에 채워진다. model은 결과에 쓴 모델이다. */
    record Request(
            UUID id,
            String company,
            String title,
            Integer year,
            ReportType report,
            String rceptNo,
            boolean withModel,
            String stage,
            String state,
            String step,
            String failure,
            String modelFailure,
            Integer issues,
            Integer errors,
            Integer unverifiable,
            String model,
            Instant createdAt) {
    }

    UUID add(Target target, Company company) {
        UUID id = UUID.randomUUID();
        jdbc.sql("""
                INSERT INTO request (id, rcept_no, company, corp_code, year, report, with_model)
                VALUES (:id, :rceptNo, :company, :corpCode, :year, :report, false)
                """)
                .param("id", id)
                .param("rceptNo", target.rceptNo())
                .param("company", company == null ? null : company.name())
                .param("corpCode", company == null ? null : company.corpCode())
                .param("year", target.year())
                .param("report", target.report() == null ? null : target.report().name())
                .update();
        return id;
    }

    int queued() {
        return jdbc.sql("SELECT count(*) FROM request WHERE stage = 'CODE' AND state = 'QUEUED'")
                .query(Integer.class)
                .single();
    }

    int countToday() {
        return jdbc.sql("SELECT count(*) FROM request WHERE created_at >= date_trunc('day', now(), 'Asia/Seoul')")
                .query(Integer.class)
                .single();
    }

    Optional<Request> find(UUID id) {
        return jdbc.sql(SELECT + "WHERE r.id = :id").param("id", id).query(Request.class).optional();
    }

    Optional<String> result(UUID id) {
        return jdbc.sql("""
                SELECT v.result FROM request r JOIN verification v ON v.id = r.verification_id WHERE r.id = :id
                """)
                .param("id", id)
                .query(String.class)
                .optional();
    }

    @Scheduled(cron = "0 30 4 * * *", zone = "Asia/Seoul")
    void deleteOldAnonymous() {
        jdbc.sql("DELETE FROM request WHERE created_at < now() - make_interval(days => :days)")
                .param("days", (int) ANONYMOUS_KEPT.toDays())
                .update();
    }
}
