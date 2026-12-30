package tieout.admin;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.Size;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import tieout.Problem;
import tieout.admin.OperatorLog.Action;
import tieout.usage.ModelBudget;

/** 최근 30일에 실패한 검증과 AI 분석. */
@RestController
@RequestMapping("/api/admin/failures")
class FailureController {

    static final int PAGE = 50;

    /** 워커가 맡았다가 실패한 것만. 회사 이름을 찾지 못한 줄은 step이, 한도로 거절한 AI 분석은 model_used가 없다. */
    private static final String FAILED = """
            FROM (SELECT id, left(account_id::text, 8) AS account, finished_at AS at, rcept_no, r.company, year,
                         report, stage = 'MODEL' AS ai, attempts,
                         CASE stage WHEN 'MODEL' THEN model_failure ELSE failure END AS reason
                  FROM request r
                  WHERE finished_at > now() - interval '30 days'
                      AND (state = 'FAILED' AND step IS NOT NULL
                           OR state = 'DONE' AND stage = 'MODEL' AND model_used AND model_failure IS NOT NULL)) r
            """;

    private final JdbcClient jdbc;
    private final OperatorLog log;
    private final ModelBudget budget;

    FailureController(JdbcClient jdbc, OperatorLog log, ModelBudget budget) {
        this.jdbc = jdbc;
        this.log = log;
        this.budget = budget;
    }

    record Reason(String reason, boolean ai, int count) {
    }

    /**
     * 접수번호로 맡겼으면 year와 report가, 공시를 찾기 전에 실패했으면 rceptNo와 title이 없다.
     *
     * @param account 맡긴 계정의 번호. 로그인하지 않고 맡겼으면 null이다
     */
    record Failure(UUID id, Instant at, String account, String rceptNo, String company, String title, Integer year,
            String report, boolean ai, String reason) {
    }

    record Page(List<Reason> reasons, List<Failure> items, int total, int size) {
    }

    /** 누가 어느 공시를 맡겼는지 본 것이라 기록을 남긴다. */
    @GetMapping
    @Transactional
    Page page(@AuthenticationPrincipal UUID operator,
            @RequestParam(defaultValue = "") @Size(max = 500) String reason,
            @RequestParam(defaultValue = "0") @Min(0) @Max(10_000) int page) {
        log.add(operator, Action.FAILURES_SEEN, null,
                (reason.isEmpty() ? "" : reason + " 이유, ") + (page + 1) + "쪽");
        List<Reason> reasons = jdbc.sql("SELECT reason, ai, count(*) " + FAILED
                + "GROUP BY reason, ai ORDER BY count(*) DESC, reason").query(Reason.class).list();
        List<Failure> items = jdbc.sql("""
                SELECT r.id, r.at, r.account, r.rcept_no, coalesce(f.company, r.company) AS company, f.title, r.year,
                       r.report, r.ai, r.reason
                """ + FAILED + """
                LEFT JOIN filing f USING (rcept_no)
                WHERE :reason IN ('', r.reason) ORDER BY r.at DESC, r.id LIMIT :size OFFSET :offset
                """).param("reason", reason).param("size", PAGE).param("offset", (long) page * PAGE)
                .query(Failure.class).list();
        int total = reasons.stream().filter(row -> reason.isEmpty() || reason.equals(row.reason()))
                .mapToInt(Reason::count).sum();
        return new Page(reasons, items, total, PAGE);
    }

    /** 같은 요청을 다시 줄 세운다. 맡긴 사람의 목록에서도 다시 진행 중으로 보인다. */
    @PostMapping("/{id}/retry")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    @Transactional
    void retry(@AuthenticationPrincipal UUID operator, @PathVariable UUID id) {
        boolean ai = jdbc.sql("SELECT ai " + FAILED + "WHERE id = :id").param("id", id).query(Boolean.class)
                .optional().orElseThrow(() -> new Problem(HttpStatus.CONFLICT, "이미 다시 돌렸거나 없는 작업입니다."));
        boolean open = budget.isOpenForNext();
        if (ai && !open) {
            throw new Problem(HttpStatus.CONFLICT, "AI 분석이 꺼져 있거나 한도에 닿아 다시 돌릴 수 없습니다.");
        }
        // 그사이 다른 창에서 다시 돌렸으면 바뀌는 줄이 없다.
        int queued = jdbc.sql("""
                UPDATE request SET state = 'QUEUED', step = NULL, failure = NULL,
                    with_model = with_model AND :open,
                    model_failure = CASE WHEN with_model AND NOT :open THEN :closed END,
                    model_questions = NULL, model_asked = NULL, model_seconds_left = NULL,
                    attempts = 0, lease_until = NULL, finished_at = NULL
                WHERE id = :id AND state IN ('DONE', 'FAILED')
                """).param("id", id).param("open", open)
                .param("closed", "지금은 AI 분석을 이용할 수 없습니다. 현재는 규칙과 계산으로 검증한 결과만 표시됩니다.").update();
        if (queued > 0) {
            log.add(operator, Action.RETRIED, id.toString(), ai ? "AI 분석" : "검증");
        }
    }
}
