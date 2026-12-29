package tieout.company;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.simple.JdbcClient;
import tieout.ApiTest;

@ApiTest
class CompaniesTest {

    @Autowired
    private Companies companies;

    @Autowired
    private JdbcClient jdbc;

    @Test
    void theClosestNameComesFirst() {
        jdbc.sql("""
                INSERT INTO company VALUES ('00000001', '새예시전자', '000001'), ('00000002', '예시전자우주', '000002'),
                    ('00000003', '예시전자', '000003'), ('00000004', 'ABC', '000004'), ('00000005', '100%', '000005')
                """).update();
        assertThat(companies.search("예시전자")).extracting("name").containsExactly("예시전자", "예시전자우주", "새예시전자");
        assertThat(companies.search("abc")).extracting("name").containsExactly("ABC");
        assertThat(companies.search("000002")).extracting("name").containsExactly("예시전자우주");
        // LIKE의 특수 문자로 읽지 않는다.
        assertThat(companies.search("%")).extracting("name").containsExactly("100%");
        assertThat(companies.search(" ")).isEmpty();
    }
}
