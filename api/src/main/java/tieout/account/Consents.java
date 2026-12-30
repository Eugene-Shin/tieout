package tieout.account;

import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;
import tieout.Problem;

/** 이용자가 무엇에 언제 동의했는지. */
@Repository
public class Consents {

    /** 버전은 화면(web/src/lib/operator.ts)과 같아야 한다. 동의를 받는 문구가 바뀌면 둘을 함께 바꾼다. */
    public enum Kind {
        /** 이용약관에 동의하고 만 18세 이상임을 확인했다. */
        TERMS("2026-12-30.3"),
        /** 공시 전 파일에서 뽑은 내용을 외부 회사로 보내는 데 동의했다. */
        FILE_ANALYSIS("2026-12-30");

        private final String version;

        Kind(String version) {
            this.version = version;
        }
    }

    private final JdbcClient jdbc;

    Consents(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    /** 지금의 문구를 보고 동의했는지 확인한다. 옛 화면을 열어 둔 채 보냈을 수 있다. */
    public void check(Kind kind, String version) {
        if (!kind.version.equals(version)) {
            throw new Problem(HttpStatus.BAD_REQUEST, "내용에 동의해야 합니다. 이미 동의했다면 화면을 새로 고친 뒤 다시 확인해 주세요.");
        }
    }

    /** 그사이 지운 계정이면 적지 않는다. */
    public void record(UUID account, Kind kind) {
        jdbc.sql("""
                INSERT INTO consent (account_id, kind, version)
                SELECT id, :kind, :version FROM account WHERE id = :id
                """)
                .param("kind", kind.name())
                .param("version", kind.version)
                .param("id", account)
                .update();
    }
}
