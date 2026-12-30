package tieout.company;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.authentication;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;

import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.test.web.servlet.assertj.MockMvcTester;
import org.springframework.test.web.servlet.assertj.MvcTestResult;
import tieout.ApiTest;
import tieout.account.AccountAuthentication;
import tieout.company.Companies.Company;

@ApiTest
class CompaniesTest {

    @Autowired
    private Companies companies;

    @Autowired
    private MockMvcTester mvc;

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

    @ParameterizedTest
    @CsvSource({
        "삼성전자, 삼성전자", "삼성 전자, 삼성전자", "(주)삼성전자, 삼성전자", "㈜삼성전자, 삼성전자", "삼성전자 주식회사, 삼성전자",
        "005930, 삼성전자", "naver, NAVER", "ＮＡＶＥＲ, NAVER", "네이버, NAVER", "엘지전자, LG전자", "lg 전자, LG전자",
        "KT, 케이티", "KT&G, 케이티앤지", "현대차, 현대자동차", "한국전력, 한국전력공사", "포스코홀딩스, POSCO홀딩스",
    })
    void differentWaysToWriteTheSameNameAreFound(String written, String name) {
        real();
        assertThat(companies.match(written).company()).extracting(Company::name).isEqualTo(name);
    }

    @ParameterizedTest
    @CsvSource({"삼성전저, 삼성전자", "삼선전자, 삼성전자", "카카우, 카카오", "셀트리언, 셀트리온", "현대자동챠, 현대자동차", "기아자동차, 기아"})
    void aSlipOfTheHandIsOnlySuggested(String written, String name) {
        real();
        assertThat(companies.match(written).company()).isNull();
        assertThat(companies.match(written).candidates()).extracting(Company::name).startsWith(name);
    }

    @ParameterizedTest
    @ValueSource(strings = {"없는회사이름", "스타벅스", "가", "기나", "카페", "!!", "(주)"})
    void unrelatedNamesAreNotSuggested(String written) {
        real();
        assertThat(companies.match(written).candidates()).isEmpty();
    }

    @Test
    void partOfANameGivesAFewCandidates() {
        real();
        assertThat(companies.match("삼성").company()).isNull();
        assertThat(companies.match("삼성").candidates()).hasSize(5).extracting(Company::name).contains("삼성전자")
                .allMatch(name -> name.startsWith("삼성"));
    }

    @Test
    void theNameOnTheListComesBeforeOtherNames() {
        real();
        // HMM의 옛 이름은 현대상선이다.
        jdbc.sql("INSERT INTO company VALUES ('00164645', 'HMM', '011200')").update();
        assertThat(companies.search("현대")).extracting(Company::name).containsExactly("현대자동차", "HMM");
        assertThat(companies.match("현대상선").company()).extracting(Company::name).isEqualTo("HMM");
    }

    @Test
    void amongCompaniesWithTheSameNameTheListedOneComesFirst() {
        real();
        assertThat(companies.match("SK").company()).isNull();
        assertThat(companies.match("SK").candidates()).hasToString("[SK(034730), SK(003600, 상장폐지)]");
    }

    @Test
    void checkingManyNeedsALoginAndHasLimits() {
        real();
        String names = "{\"names\": [\"삼성전저\", \"현대차\", \"없는회사이름\"]}";
        assertThat(check(null, names)).hasStatus(401);
        assertThat(check(null, "{\"names\": [\"현대차\"]}")).hasStatusOk().bodyJson().isLenientlyEqualTo("""
                [{"company": {"name": "현대자동차"}, "candidates": []}]
                """);
        UUID me = UUID.randomUUID();
        assertThat(check(me, names)).hasStatusOk().bodyJson().isLenientlyEqualTo("""
                [{"company": null, "candidates": [{"name": "삼성전자", "stockCode": "005930"}, {"name": "삼성전기"}]},
                 {"company": {"name": "현대자동차", "corpCode": "00164742"}, "candidates": []},
                 {"company": null, "candidates": []}]
                """);
        assertThat(check(me, "{\"names\": []}")).hasStatus(400);
        assertThat(check(me, "{\"names\": [\" \"]}")).hasStatus(400);
        assertThat(check(me, "{\"names\": [\"" + "가".repeat(101) + "\"]}")).hasStatus(400);
        assertThat(check(me, "{\"names\": [" + "\"가\",".repeat(50) + "\"가\"]}")).hasStatus(400);
        for (int i = 1; i < CheckLimit.A_MINUTE; i++) {
            assertThat(check(me, names)).hasStatusOk();
        }
        assertThat(check(me, names)).hasStatus(429);
        assertThat(check(UUID.randomUUID(), names)).hasStatusOk();
    }

    private MvcTestResult check(UUID account, String json) {
        var post = mvc.post().uri("/api/companies/check").with(csrf()).contentType(MediaType.APPLICATION_JSON)
                .content(json);
        return (account == null ? post : post.with(authentication(new AccountAuthentication(account)))).exchange();
    }

    /** 실제 상장사의 고유번호와 이름. 다른 이름은 company-names.csv에서 온다. */
    private void real() {
        jdbc.sql("""
                INSERT INTO company VALUES
                    ('00126380', '삼성전자', '005930'), ('00126371', '삼성전기', '009150'),
                    ('00126229', '삼성물산', '000830'), ('00149655', '삼성물산', '028260'),
                    ('00126256', '삼성생명', '032830'), ('00126362', '삼성SDI', '006400'),
                    ('00181712', 'SK', '034730'), ('00144155', 'SK', '003600'), ('00266961', 'NAVER', '035420'),
                    ('00401731', 'LG전자', '066570'), ('00190321', '케이티', '030200'), ('00244455', '케이티앤지', '033780'),
                    ('00164742', '현대자동차', '005380'), ('00159193', '한국전력공사', '015760'),
                    ('00155319', 'POSCO홀딩스', '005490'), ('00258801', '카카오', '035720'),
                    ('00413046', '셀트리온', '068270'), ('00106641', '기아', '000270'), ('00790501', '한진해운', '117930')
                """).update();
    }
}
