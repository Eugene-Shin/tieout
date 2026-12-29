package tieout.verification;

import org.springframework.http.MediaType;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

/** 워커가 올려 둔 규칙 목록. 규칙 파일(rules/)을 읽는 코드는 워커에만 있다. */
@RestController
public class RuleController {

    private final JdbcClient jdbc;

    RuleController(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    @GetMapping(value = "/api/rules", produces = MediaType.APPLICATION_JSON_VALUE)
    public String rules() {
        return jdbc.sql("SELECT rules FROM rule_catalog").query(String.class).optional().orElse("[]");
    }
}
