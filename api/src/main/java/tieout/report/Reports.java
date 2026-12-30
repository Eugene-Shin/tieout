package tieout.report;

import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Repository;
import tieout.Problem;

/** 이용자가 이상하다고 알린 판정. */
@Repository
class Reports {

    /** 여러 주소에서 쏟아부어도 이보다 많이 쌓이지 않는다. */
    static final int A_DAY = 300;

    private final JdbcClient jdbc;

    Reports(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    /** 공시 전 파일의 결과이면 항목 이름을 버린다. 계정과목 이름에도 파일 내용이 있을 수 있다. */
    void add(ReportController.Report report) {
        if (report.rceptNo() != null && jdbc.sql("SELECT 1 FROM filing WHERE rcept_no = :no")
                .param("no", report.rceptNo()).query(Integer.class).optional().isEmpty()) {
            throw new Problem(HttpStatus.BAD_REQUEST, "검증한 적이 없는 공시입니다.");
        }
        int added = jdbc.sql("""
                INSERT INTO report (rcept_no, rule, verdict, item, note)
                SELECT CAST(:rceptNo AS text), :rule, :verdict, :item, :note
                WHERE (SELECT count(*) FROM report WHERE at > now() - interval '1 day') < :most
                """)
                .param("rceptNo", report.rceptNo()).param("rule", report.rule()).param("verdict", report.verdict())
                .param("item", report.rceptNo() == null ? null : report.item()).param("note", report.note().strip())
                .param("most", A_DAY).update();
        if (added == 0) {
            throw new Problem(HttpStatus.TOO_MANY_REQUESTS, "지금은 신고를 받을 수 없습니다. 문의 이메일로 알려 주세요.");
        }
    }

    @Scheduled(cron = "0 15 0 * * *", zone = "Asia/Seoul")
    void forgetOld() {
        jdbc.sql("DELETE FROM report WHERE at < now() - interval '1 year'").update();
    }
}
