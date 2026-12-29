package tieout.account;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.List;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.test.context.ActiveProfiles;
import tieout.AtOnce;

/** 로그인과 해제가 동시에 와도 계정이 갈라지거나 잠기지 않는다. */
@SpringBootTest
@ActiveProfiles("test")
class AccountsAtOnceTest {

    private static final Identity NAVER = new Identity(Provider.NAVER, "at-once", null);
    private static final Identity KAKAO = new Identity(Provider.KAKAO, "at-once", null);

    @Autowired
    private Accounts accounts;

    @Autowired
    private JdbcClient jdbc;

    @AfterEach
    void clean() {
        jdbc.sql("DELETE FROM login").update();
        jdbc.sql("DELETE FROM account").update();
    }

    @Test
    void aFirstLoginMakesOneAccount() throws InterruptedException {
        List<Object> made = AtOnce.run(12,
                () -> accounts.create(NAVER).or(() -> accounts.find(NAVER)).orElseThrow());
        assertThat(made).hasOnlyElementsOfType(UUID.class);
        assertThat(made.stream().distinct()).hasSize(1);
        assertThat(jdbc.sql("SELECT count(*) FROM account").query(Integer.class).single()).isEqualTo(1);
    }

    @Test
    void oneLoginIsConnectedToOneAccount() throws InterruptedException {
        accounts.create(NAVER);
        List<UUID> two = List.of(accounts.find(NAVER).orElseThrow(),
                accounts.create(new Identity(Provider.GOOGLE, "at-once", null)).orElseThrow());
        AtomicInteger next = new AtomicInteger();
        List<Object> connected = AtOnce.run(2, () -> accounts.connect(two.get(next.getAndIncrement()), KAKAO));
        assertThat(connected).containsExactlyInAnyOrder(true, false);
    }

    @Test
    void theLastLoginIsNeverRemoved() throws InterruptedException {
        for (int i = 0; i < 10; i++) {
            UUID account = accounts.create(NAVER).orElseThrow();
            accounts.connect(account, KAKAO);
            List<Provider> both = List.of(Provider.NAVER, Provider.KAKAO);
            AtomicInteger next = new AtomicInteger();
            List<Object> removed = AtOnce.run(2, () -> accounts.disconnect(account, both.get(next.getAndIncrement())));
            assertThat(removed).filteredOn(answer -> ((Optional<?>) answer).isPresent()).hasSize(1);
            assertThat(accounts.logins(account)).hasSize(1);
            clean();
        }
    }
}
