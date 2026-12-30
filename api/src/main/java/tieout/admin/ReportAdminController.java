package tieout.admin;

import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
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
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import tieout.Problem;
import tieout.admin.OperatorLog.Action;

/** 이용자가 알린 판정을 보고 확인을 마쳤다고 적는다. */
@RestController
@RequestMapping("/api/admin/reports")
class ReportAdminController {

    static final int PAGE = 50;

    private final JdbcClient jdbc;
    private final OperatorLog log;

    ReportAdminController(JdbcClient jdbc, OperatorLog log) {
        this.jdbc = jdbc;
        this.log = log;
    }

    /** rceptNo와 company는 공시 전 파일의 결과이면 null. */
    record Report(long id, Instant at, String rceptNo, String company, String rule, String verdict, String item,
            String note, boolean done) {
    }

    record Page(List<Report> items, int total, int size) {
    }

    record Done(@NotNull Boolean done) {
    }

    @GetMapping
    Page page(@RequestParam(defaultValue = "false") boolean done,
            @RequestParam(defaultValue = "0") @Min(0) @Max(10_000) int page) {
        List<Report> items = jdbc.sql("""
                SELECT id, at, rcept_no, company, rule, verdict, item, note, done_at IS NOT NULL AS done
                FROM report LEFT JOIN filing USING (rcept_no)
                WHERE (done_at IS NOT NULL) = :done
                ORDER BY id DESC LIMIT :size OFFSET :offset
                """).param("done", done).param("size", PAGE).param("offset", (long) page * PAGE)
                .query(Report.class).list();
        return new Page(items, jdbc.sql("SELECT count(*) FROM report WHERE (done_at IS NOT NULL) = :done")
                .param("done", done).query(Integer.class).single(), PAGE);
    }

    @PostMapping("/{id}/done")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    @Transactional
    void done(@AuthenticationPrincipal UUID operator, @PathVariable long id, @Valid @RequestBody Done given) {
        if (jdbc.sql("UPDATE report SET done_at = CASE WHEN :done THEN now() END WHERE id = :id")
                .param("done", given.done()).param("id", id).update() == 0) {
            throw new Problem(HttpStatus.NOT_FOUND, "신고를 찾을 수 없습니다.");
        }
        log.add(operator, given.done() ? Action.REPORT_DONE : Action.REPORT_REOPENED, String.valueOf(id), null);
    }
}
