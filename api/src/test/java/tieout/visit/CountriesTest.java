package tieout.visit;

import static org.assertj.core.api.Assertions.assertThat;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class CountriesTest {

    @TempDir
    private Path folder;

    @Test
    void anAddressBelongsToTheRangeAroundIt() throws IOException {
        Path file = folder.resolve("countries.csv");
        Files.writeString(file, "1.0.0.0/24,AU\n203.0.113.0/25,KR\n255.255.255.0/24,US\n");
        Countries countries = new Countries(file.toString());
        assertThat(countries.of("1.0.0.0")).isEqualTo("AU");
        assertThat(countries.of("203.0.113.127")).isEqualTo("KR");
        assertThat(countries.of("203.0.113.128")).isNull();
        assertThat(countries.of("0.255.255.255")).isNull();
        assertThat(countries.of("255.255.255.255")).isEqualTo("US");
        assertThat(countries.of("2001:db8::1")).isNull();
        // 깨진 목록이 오면 있던 것을 쓴다.
        Files.writeString(file, "이상한 줄\n");
        countries.load();
        assertThat(countries.of("1.0.0.0")).isEqualTo("AU");
    }

    @Test
    void withoutAListNoCountryIsKnown() {
        assertThat(new Countries("").of("1.0.0.0")).isNull();
        assertThat(new Countries(folder.resolve("none").toString()).of("1.0.0.0")).isNull();
    }
}
