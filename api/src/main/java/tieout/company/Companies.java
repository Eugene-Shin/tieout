package tieout.company;

import java.util.List;
import java.util.Locale;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

@Repository
public class Companies {

    private static final int SHOWN = 8;

    private final JdbcClient jdbc;

    Companies(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    public record Company(String corpCode, String name, String stockCode) {
    }

    /** 이름의 일부나 종목코드로 찾는다. 이름이 같은 것, 앞부분이 같은 것, 나머지 순서다. */
    public List<Company> search(String text) {
        String wanted = text.strip().toLowerCase(Locale.ROOT);
        if (wanted.isEmpty()) {
            return List.of();
        }
        return jdbc.sql("""
                SELECT corp_code, name, stock_code FROM company
                WHERE position(:wanted IN lower(name)) > 0 OR stock_code = :wanted
                ORDER BY lower(name) <> :wanted, NOT starts_with(lower(name), :wanted), length(name), name
                LIMIT :shown
                """)
                .param("wanted", wanted)
                .param("shown", SHOWN)
                .query(Company.class)
                .list();
    }

    public List<Company> named(String name) {
        return jdbc.sql("SELECT corp_code, name, stock_code FROM company WHERE lower(name) = :name LIMIT 2")
                .param("name", name.strip().toLowerCase(Locale.ROOT))
                .query(Company.class)
                .list();
    }

    public List<Company> coded(String corpCode) {
        return jdbc.sql("SELECT corp_code, name, stock_code FROM company WHERE corp_code = :code")
                .param("code", corpCode)
                .query(Company.class)
                .list();
    }
}
