package tieout.admin;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.UUID;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.test.web.servlet.assertj.MockMvcTester;
import org.springframework.test.web.servlet.assertj.MvcTestResult;
import tieout.ApiTest;
import tieout.usage.AccountUsage;
import tieout.usage.ModelBudget;

@ApiTest
class SettingsTest {

    @Autowired
    private MockMvcTester mvc;

    @Autowired
    private JdbcClient jdbc;

    @Autowired
    private ModelBudget budget;

    @Autowired
    private AccountUsage usage;

    private AdminBrowser operator;

    @BeforeEach
    void enter() {
        operator = AdminBrowser.entered(mvc, jdbc);
    }

    @AfterEach
    void reset() {
        jdbc.sql("UPDATE setting SET model_open = true, model_daily = NULL, account_model_daily = NULL").update();
    }

    @Test
    void theOperatorTurnsAnalysesOffAndOn() {
        assertThat(budget.isOpen()).isTrue();
        assertThat(save(false, null, null)).hasStatus(204);
        assertThat(budget.isOpen()).isFalse();
        assertThat(mvc.get().uri("/api/session")).bodyJson().extractingPath("$.modelReady").isEqualTo(false);
        assertThat(operator.get("/settings")).bodyJson().extractingPath("$.modelOpen").isEqualTo(false);
        assertThat(save(true, null, null)).hasStatus(204);
        assertThat(budget.isOpen()).isTrue();
        assertThat(jdbc.sql("SELECT detail FROM operator_log WHERE action = 'SETTINGS_CHANGED' ORDER BY id")
                .query(String.class).list().get(0)).startsWith("AI 분석 끔");
    }

    @Test
    void limitsReplaceTheServerDefaultsUntilTheyAreCleared() {
        UUID account = AdminBrowser.account(jdbc);
        int before = usage.model(account).limit();
        assertThat(save(true, 0, before + 7)).hasStatus(204);
        assertThat(budget.isOpen()).isFalse();
        assertThat(usage.model(account).limit()).isEqualTo(before + 7);
        assertThat(operator.get("/settings")).bodyJson().isLenientlyEqualTo("""
                {"modelDaily": 0, "accountModelDaily": %d, "defaultAccountModelDaily": %d, "usedToday": 0}
                """.formatted(before + 7, before));
        assertThat(save(true, null, null)).hasStatus(204);
        assertThat(budget.isOpen()).isTrue();
        assertThat(usage.model(account).limit()).isEqualTo(before);
    }

    @Test
    void limitsOutOfRangeAreRefused() {
        assertThat(save(true, -1, null)).hasStatus(400);
        assertThat(save(true, null, 100_000)).hasStatus(400);
        assertThat(operator.post("/settings", "{\"modelDaily\": 3}")).hasStatus(400);
    }

    private MvcTestResult save(boolean open, Integer daily, Integer account) {
        return operator.post("/settings", "{\"modelOpen\": %s, \"modelDaily\": %s, \"accountModelDaily\": %s}"
                .formatted(open, daily, account));
    }
}
