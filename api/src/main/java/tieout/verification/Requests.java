package tieout.verification;

import java.sql.Types;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Repository;
import tieout.Limits;
import tieout.ReportType;
import tieout.company.Companies.Company;

/** 검증 요청(대기열)과 결과. 상태를 바꾸는 것은 워커다. */
@Repository
public class Requests {

    /** 로그인하지 않은 요청을 남겨 두는 기간. 결과는 공시별로 따로 남는다. */
    private static final Duration ANONYMOUS_KEPT = Duration.ofDays(7);

    private static final int PAGE = 20;

    private static final String SELECT = """
            SELECT r.id, coalesce(f.company, r.company) AS company, f.title, r.year, r.report, r.rcept_no,
                   r.with_model, r.stage, r.state, r.step, r.failure, r.model_failure,
                   v.issues, v.errors, v.unverifiable, v.model, v.new_year, r.created_at,
                   r.model_questions, r.model_asked, q.ahead,
                   CASE r.state WHEN 'RUNNING' THEN r.model_seconds_left ELSE q.wait END AS seconds_left
            FROM request r
            LEFT JOIN filing f USING (rcept_no)
            LEFT JOIN verification v ON v.id = r.verification_id
            LEFT JOIN LATERAL (
                SELECT count(*) AS ahead, coalesce(sum(coalesce(o.model_seconds_left, :expected)), 0) AS wait
                FROM request o
                WHERE o.stage = 'MODEL' AND (o.state = 'RUNNING'
                      OR o.state = 'QUEUED' AND (o.turn, o.created_at) < (r.turn, r.created_at))
            ) q ON r.stage = 'MODEL' AND r.state = 'QUEUED'
            """;

    /** 규칙이 바뀌면 새 결과가 생긴다. 같은 때의 것이면 AI 분석까지 한 것을 고른다. */
    private static final String LATEST = """
            FROM verification v JOIN filing f USING (rcept_no) WHERE v.rcept_no = :rceptNo
            ORDER BY v.engine = (SELECT engine FROM verification WHERE rcept_no = :rceptNo
                                 ORDER BY created_at DESC LIMIT 1) DESC,
                     v.model IS NOT NULL DESC, v.created_at DESC
            LIMIT 1
            """;

    private final JdbcClient jdbc;
    private final Limits limits;

    Requests(JdbcClient jdbc, Limits limits) {
        this.jdbc = jdbc;
        this.limits = limits;
    }

    /** issues부터 model까지는 결과가 나온 뒤에 채워진다. model은 결과에 쓴 모델, newYear는 아직 확인하지 않은
     * 새 사업연도의 공시이면 그 연도다. ahead는 AI 분석의 차례를 기다릴 때 앞에 있는 분석의 수, secondsLeft는
     * 기다릴 때는 시작까지, 분석할 때는 끝까지 남은 시간의 어림이다. */
    public record Request(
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
            Integer newYear,
            Instant createdAt,
            Integer modelQuestions,
            Integer modelAsked,
            Integer ahead,
            Integer secondsLeft) {
    }

    /** 목록을 거르는 상태. */
    public enum Status {
        RUNNING, DONE, FAILED
    }

    /** total은 거른 뒤의 전체 수다. */
    public record Page(List<Request> items, int total, int size) {
    }

    /** account는 로그인하지 않았으면 null. */
    UUID add(UUID account, Target target, Company company, int line) {
        UUID id = UUID.randomUUID();
        jdbc.sql("""
                INSERT INTO request (id, account_id, rcept_no, company, corp_code, year, report, with_model, line, turn)
                SELECT :id, :account, :rceptNo, :company, :corpCode, :year, :report, :withModel, :line,
                       (SELECT count(*) FROM request WHERE account_id = :account AND state = 'QUEUED')
                """)
                .param("id", id)
                .param("account", account, Types.OTHER)
                .param("withModel", target.wantsModel())
                .param("line", line)
                .param("rceptNo", target.rceptNo())
                .param("company", company == null ? null : company.name())
                .param("corpCode", company == null ? null : company.corpCode())
                .param("year", target.year())
                .param("report", target.report() == null ? null : target.report().name())
                .update();
        return id;
    }

    /** 넣지 못한 줄. 여러 건을 넣은 사람이 어느 줄이 왜 빠졌는지 목록에서 본다. */
    void addFailed(UUID account, Target target, String failure, int line) {
        jdbc.sql("""
                INSERT INTO request (id, account_id, company, year, report, with_model, line, state, failure,
                                     finished_at)
                VALUES (:id, :account, :company, :year, :report, false, :line, 'FAILED', :failure, now())
                """)
                .param("id", UUID.randomUUID())
                .param("account", account)
                .param("company", target.company().strip())
                .param("year", target.year())
                .param("report", target.report().name())
                .param("line", line)
                .param("failure", failure)
                .update();
    }

    /** AI 분석을 맡기지 못한 까닭을 적는다. 코드 검증은 그대로 한다. */
    void refuseModel(UUID id, String reason) {
        jdbc.sql("UPDATE request SET with_model = false, model_failure = :reason WHERE id = :id")
                .param("reason", reason)
                .param("id", id)
                .update();
    }

    public Page list(UUID account, String text, Status status, int page) {
        String wanted = text.strip().toLowerCase(Locale.ROOT);
        String where = """
                WHERE r.account_id = :account
                  AND (:wanted = '' OR position(:wanted IN lower(coalesce(f.company, r.company, ''))) > 0
                       OR r.rcept_no = :wanted)
                  AND (:status = ''
                       OR :status = CASE WHEN r.state IN ('DONE', 'FAILED') THEN r.state ELSE 'RUNNING' END)
                """;
        Map<String, Object> params = Map.of("account", account, "wanted", wanted,
                "status", status == null ? "" : status.name(), "size", PAGE, "skip", page * PAGE,
                "expected", limits.model().expectedSeconds());
        List<Request> items = jdbc.sql(SELECT + where
                + "ORDER BY r.created_at DESC, r.line, r.id LIMIT :size OFFSET :skip")
                .params(params)
                .query(Request.class)
                .list();
        int total = jdbc.sql("SELECT count(*) FROM request r LEFT JOIN filing f USING (rcept_no) " + where)
                .params(params)
                .query(Integer.class)
                .single();
        return new Page(items, total, PAGE);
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
        return jdbc.sql(SELECT + "WHERE r.id = :id")
                .param("id", id)
                .param("expected", limits.model().expectedSeconds())
                .query(Request.class).optional();
    }

    /** 이 사람이 볼 수 있는 요청. 로그인하지 않고 한 요청은 주인이 없어 누구나 본다. account는 모르면 null. */
    public Optional<Request> findFor(UUID account, UUID id) {
        return jdbc.sql(SELECT + "WHERE r.id = :id AND (r.account_id IS NULL OR r.account_id = :account)")
                .param("id", id)
                .param("expected", limits.model().expectedSeconds())
                .param("account", account, Types.OTHER)
                .query(Request.class)
                .optional();
    }

    public Optional<String> result(UUID id) {
        return jdbc.sql("""
                SELECT v.result FROM request r JOIN verification v ON v.id = r.verification_id WHERE r.id = :id
                """)
                .param("id", id)
                .query(String.class)
                .optional();
    }

    /** 일치와 검증 불가의 목록. gzip으로 줄인 JSON이다. 전에 저장한 결과에는 없다. */
    public Optional<byte[]> details(UUID id) {
        return jdbc.sql("""
                SELECT v.details FROM request r JOIN verification v ON v.id = r.verification_id
                WHERE r.id = :id AND v.details IS NOT NULL
                """)
                .param("id", id)
                .query(byte[].class)
                .optional();
    }

    /** 요청과 관계없이 저장된 결과. */
    public record Saved(String rceptNo, String company, String title, int issues, int errors, int unverifiable,
            String model, Instant createdAt) {
    }

    public Optional<Saved> saved(String rceptNo) {
        return jdbc.sql("SELECT v.rcept_no, f.company, f.title, v.issues, v.errors, v.unverifiable, v.model, "
                + "v.created_at " + LATEST)
                .param("rceptNo", rceptNo)
                .query(Saved.class)
                .optional();
    }

    public Optional<String> savedResult(String rceptNo) {
        return jdbc.sql("SELECT v.result " + LATEST).param("rceptNo", rceptNo).query(String.class).optional();
    }

    public Optional<byte[]> savedDetails(String rceptNo) {
        return jdbc.sql("SELECT v.details " + LATEST).param("rceptNo", rceptNo).query(byte[].class).list().stream()
                .filter(Objects::nonNull).findFirst();
    }

    @Scheduled(cron = "0 30 4 * * *", zone = "Asia/Seoul")
    void deleteOldAnonymous() {
        jdbc.sql("DELETE FROM request WHERE account_id IS NULL AND created_at < now() - make_interval(days => :days)")
                .param("days", (int) ANONYMOUS_KEPT.toDays())
                .update();
    }
}
