package tieout.account;

import java.time.Instant;
import java.util.List;
import java.util.Optional;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Transactional;
import tieout.connect.Connections;
import tieout.usage.AccountUsage;
import tieout.usage.AccountUsage.Used;

/** 계정과 그 계정에 연결된 로그인. */
@Repository
class Accounts {

    private final JdbcClient jdbc;
    private final Secrets secrets;
    private final AccountUsage usage;
    private final Connections connections;
    private final Consents consents;

    Accounts(JdbcClient jdbc, Secrets secrets, AccountUsage usage, Connections connections,
            Consents consents) {
        this.jdbc = jdbc;
        this.secrets = secrets;
        this.usage = usage;
        this.connections = connections;
        this.consents = consents;
    }

    record Login(Provider provider, Instant createdAt) {
    }

    /** 해제한 로그인. 로그인 서비스에도 알릴 때 쓴다. */
    record Removed(Provider provider, byte[] refreshToken) {
    }

    Optional<UUID> find(Identity identity) {
        return jdbc.sql("SELECT account_id FROM login WHERE provider = :provider AND subject = :subject")
                .param("provider", identity.provider().name())
                .param("subject", identity.subject())
                .query(UUID.class)
                .optional();
    }

    List<Login> logins(UUID account) {
        return jdbc.sql("SELECT provider, created_at FROM login WHERE account_id = :account ORDER BY created_at")
                .param("account", account)
                .query(Login.class)
                .list();
    }

    /** 약관에 동의한 이 로그인으로 새 계정을 만든다. 그사이 다른 창에서 만들었으면 비어 있다. */
    @Transactional
    Optional<UUID> create(Identity identity) {
        UUID account = UUID.randomUUID();
        usage.open(account, secrets.hash(identity.provider(), identity.subject()));
        if (!connect(account, identity)) {
            jdbc.sql("DELETE FROM account WHERE id = :id").param("id", account).update();
            return Optional.empty();
        }
        consents.record(account, Consents.Kind.TERMS);
        return Optional.of(account);
    }

    /** 이미 다른 계정에 연결됐거나, 이 계정에 같은 서비스의 로그인이 있으면 연결하지 않는다. */
    boolean connect(UUID account, Identity identity) {
        return jdbc.sql("""
                INSERT INTO login (provider, subject, account_id, refresh_token)
                VALUES (:provider, :subject, :account, :token)
                ON CONFLICT DO NOTHING
                """)
                .param("provider", identity.provider().name())
                .param("subject", identity.subject())
                .param("account", account)
                .param("token", identity.refreshToken())
                .update() == 1;
    }

    /** 다시 로그인할 때 받은 토큰으로 바꾼다. Google은 처음 동의할 때만 준다. */
    void refresh(Identity identity) {
        if (identity.refreshToken() != null) {
            jdbc.sql("UPDATE login SET refresh_token = :token WHERE provider = :provider AND subject = :subject")
                    .param("token", identity.refreshToken())
                    .param("provider", identity.provider().name())
                    .param("subject", identity.subject())
                    .update();
        }
    }

    /** 하나 남은 로그인은 해제하지 않는다. 해제하면 다시 들어올 수 없다. */
    @Transactional
    Optional<Removed> disconnect(UUID account, Provider provider) {
        usage.lock(account);
        Used used = usage.usedWithFailures(account);
        return jdbc.sql("""
                DELETE FROM login WHERE account_id = :account AND provider = :provider
                    AND (SELECT count(*) FROM login WHERE account_id = :account) > 1
                RETURNING subject, refresh_token
                """)
                .param("account", account)
                .param("provider", provider.name())
                .query((row, number) -> {
                    // 해제한 로그인으로 새 계정을 만들어 한도나 정지를 피하지 못하게 한다.
                    usage.keep(account, secrets.hash(provider, row.getString(1)), used);
                    return new Removed(provider, row.getBytes(2));
                })
                .optional();
    }

    /** 계정과 검증 목록을 지운다. 공시별 결과는 누가 요청했는지 적혀 있지 않아 남는다. */
    @Transactional
    List<Removed> delete(UUID account) {
        usage.lock(account);
        Used used = usage.usedWithFailures(account);
        jdbc.sql("SELECT provider, subject FROM login WHERE account_id = :account")
                .param("account", account)
                .query((row, number) -> secrets.hash(Provider.valueOf(row.getString(1)), row.getString(2)))
                .list()
                .forEach(login -> usage.keep(account, login, used));
        List<Removed> removed = jdbc.sql(
                "DELETE FROM login WHERE account_id = :account RETURNING provider, refresh_token")
                .param("account", account)
                .query(Removed.class)
                .list();
        connections.removeAll(account);
        jdbc.sql("DELETE FROM account WHERE id = :account").param("account", account).update();
        return removed;
    }
}
