package tieout.usage;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;
import tieout.Limits;

/** 운영 화면에서 바꾸는 AI 분석의 설정. 바꾸면 다음 요청부터 바로 쓴다. 워커도 setting 표를 본다. */
@Repository
public class ModelSettings {

    private final JdbcClient jdbc;
    private final Limits limits;

    ModelSettings(JdbcClient jdbc, Limits limits) {
        this.jdbc = jdbc;
        this.limits = limits;
    }

    /** 한도가 null이면 서버의 기본값을 쓴다. */
    public record Given(boolean modelOpen, Integer modelDaily, Integer accountModelDaily) {
    }

    public Given given() {
        return jdbc.sql("SELECT model_open, model_daily, account_model_daily FROM setting")
                .query(Given.class).single();
    }

    public void save(Given given) {
        jdbc.sql("UPDATE setting SET model_open = :open, model_daily = :daily, account_model_daily = :account")
                .param("open", given.modelOpen()).param("daily", given.modelDaily())
                .param("account", given.accountModelDaily()).update();
    }

    public int defaultDaily() {
        return limits.model().daily();
    }

    public int defaultAccountDaily() {
        return limits.accountModelDaily();
    }

    int accountDaily() {
        Integer given = given().accountModelDaily();
        return given == null ? defaultAccountDaily() : given;
    }
}
