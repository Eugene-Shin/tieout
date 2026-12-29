package tieout.verification;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.Iterator;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.stream.Stream;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.test.context.ActiveProfiles;
import tieout.AtOnce;
import tieout.Limits;

/** 요청이 동시에 와도 한도를 지킨다. 진짜 트랜잭션이라 되돌리지 않고 지운다. */
@SpringBootTest
@ActiveProfiles("test")
class RequestsAtOnceTest {

    @Autowired
    private VerificationService service;

    @Autowired
    private Limits limits;

    @Autowired
    private JdbcClient jdbc;

    @AfterEach
    void clean() {
        jdbc.sql("DELETE FROM request").update();
        jdbc.sql("DELETE FROM account").update();
        jdbc.sql("DELETE FROM model_usage").update();
    }

    @Test
    void oneAccountStaysWithinItsDailyLimit() throws InterruptedException {
        UUID account = account(limits.accountDaily() - 3);
        List<Object> answers = AtOnce.run(20, () -> service.request(account, target(false)));
        assertThat(answers).filteredOn(UUID.class::isInstance).hasSize(3);
        assertThat(count("true")).isEqualTo(3);
    }

    @Test
    void theMonthlyBudgetHoldsAcrossAccounts() throws InterruptedException {
        // 분석 두 개의 어림값만 남긴다.
        double all = limits.model().monthlyUsd() / limits.model().hourlyUsd() * 3600;
        jdbc.sql("INSERT INTO model_usage VALUES ((now() AT TIME ZONE 'Asia/Seoul')::date, :seconds)")
                .param("seconds", all - 2 * limits.model().expectedSeconds() + 1).update();
        Iterator<UUID> accounts = new ConcurrentLinkedQueue<>(
                Stream.generate(() -> account(0)).limit(20).toList()).iterator();
        AtOnce.run(20, () -> {
            UUID account;
            synchronized (accounts) {
                account = accounts.next();
            }
            return service.request(account, target(true));
        });
        assertThat(count("true")).isEqualTo(20);
        assertThat(count("with_model")).isEqualTo(2);
    }

    private static Target target(boolean withModel) {
        return new Target("20260399000001", null, null, null, null, withModel);
    }

    private int count(String where) {
        return jdbc.sql("SELECT count(*) FROM request WHERE " + where).query(Integer.class).single();
    }

    private UUID account(int used) {
        UUID id = UUID.randomUUID();
        jdbc.sql("INSERT INTO account VALUES (:id, (now() AT TIME ZONE 'Asia/Seoul')::date, :used, 0)")
                .param("id", id).param("used", used).update();
        return id;
    }
}
