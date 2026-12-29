package tieout.connect;

import java.time.Instant;
import java.util.List;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Repository;

/** 계정이 연결한 앱. */
@Repository
public class Connections {

    private final JdbcClient jdbc;

    Connections(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    /**
     * 연결된 앱 하나.
     *
     * @param name 앱이 스스로 적은 이름
     * @param host 앱의 설명 문서가 있는 곳
     * @param scopes 지금 허락된 모든 권한. 접근 토큰의 권한은 앱이 줄여 받을 수 있어 보지 않는다.
     *               다시 연결하며 줄여도 앞서 한 연결은 남는다.
     */
    record Connection(String id, String name, String host, Instant connectedAt, List<String> scopes) {
    }

    /** 어느 앱이 어느 계정으로 무엇을 할 수 있는지. appName은 앱이 스스로 적은 이름이다. */
    public record Access(UUID account, String app, String appName, Set<String> scopes) {
    }

    /** 앱이 보낸 접근 토큰이 허락하는 것. 계정을 지웠거나 연결을 해제했으면 비어 있다. */
    public Optional<Access> access(String accessToken) {
        return jdbc.sql("""
                SELECT a.id, c.id AS app, c.name, o.access_token_scopes
                FROM oauth2_authorization o JOIN account a ON a.id::text = o.principal_name
                    JOIN connected_app c ON c.id = o.registered_client_id
                WHERE o.access_token_value = :token AND o.access_token_expires_at > now()
                  AND NOT (o.access_token_metadata::jsonb -> 'metadata.token.invalidated')::boolean
                """)
                .param("token", HashedAuthorizations.hash(accessToken))
                .query((row, number) -> new Access(row.getObject("id", UUID.class), row.getString("app"),
                        row.getString("name"), Set.of(row.getString("access_token_scopes").split(","))))
                .optional();
    }

    List<Connection> of(UUID account) {
        return jdbc.sql("""
                SELECT c.id, c.name, substring(c.id FROM 'https://([^/]+)') AS host,
                       min(o.created_at) AS connected_at,
                       string_agg(o.authorized_scopes, ',') AS scopes
                FROM oauth2_authorization o JOIN connected_app c ON c.id = o.registered_client_id
                WHERE o.principal_name = :account AND o.refresh_token_expires_at > now()
                  AND NOT (o.refresh_token_metadata::jsonb -> 'metadata.token.invalidated')::boolean
                GROUP BY c.id ORDER BY connected_at
                """)
                .param("account", account.toString())
                .query((row, number) -> {
                    List<String> granted = List.of(row.getString("scopes").split(","));
                    return new Connection(row.getString("id"), row.getString("name"), row.getString("host"),
                            row.getTimestamp("connected_at").toInstant(),
                            ConnectConfig.SCOPES.stream().filter(granted::contains).toList());
                })
                .list();
    }

    void remove(UUID account, String app) {
        jdbc.sql("DELETE FROM oauth2_authorization WHERE principal_name = :account AND registered_client_id = :app")
                .param("account", account.toString())
                .param("app", app)
                .update();
    }

    public void removeAll(UUID account) {
        jdbc.sql("DELETE FROM oauth2_authorization WHERE principal_name = :account")
                .param("account", account.toString())
                .update();
    }

    /** 끝난 연결, 이용자가 답하지 않은 요청, 아무도 연결하지 않은 앱을 지운다. */
    @Scheduled(cron = "0 15 * * * *")
    void forgetEnded() {
        jdbc.sql("""
                DELETE FROM oauth2_authorization WHERE refresh_token_expires_at < now()
                    OR (refresh_token_value IS NULL AND created_at < now() - interval '1 hour')
                """).update();
        jdbc.sql("""
                DELETE FROM connected_app c WHERE fetched_at < now() - interval '1 day'
                    AND NOT EXISTS (SELECT FROM oauth2_authorization WHERE registered_client_id = c.id)
                """).update();
    }
}
