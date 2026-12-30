package tieout.admin;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.time.Instant;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

/** RFC 6238 부록 B의 예시(SHA-1)를 여섯 자리로 줄여 맞춰 본다. */
class OperatorCodeTest {

    /** "12345678901234567890"을 base32로 적은 것. */
    private static final String KEY = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ";

    private final OperatorCode code = new OperatorCode(KEY);

    @ParameterizedTest
    @CsvSource({"59, 287082", "1111111109, 081804", "1111111111, 050471", "1234567890, 005924",
        "2000000000, 279037", "20000000000, 353130"})
    void theExamplesOfTheStandardAreAccepted(long second, String expected) {
        assertThat(code.step(expected, Instant.ofEpochSecond(second))).hasValue(second / 30);
    }

    @Test
    void aCodeIsGoodForTheStepsRightBeforeAndAfter() {
        assertThat(code.step("287082", Instant.ofEpochSecond(89))).hasValue(1);
        assertThat(code.step("287082", Instant.ofEpochSecond(29))).hasValue(1);
        assertThat(code.step("287082", Instant.ofEpochSecond(90))).isEmpty();
        assertThat(code.step("287083", Instant.ofEpochSecond(59))).isEmpty();
        assertThat(code.step("", Instant.ofEpochSecond(59))).isEmpty();
    }

    @Test
    void aKeyMayBeSpacedAndLowerCase() {
        assertThat(new OperatorCode("gezd gnbv gy3t qojq gezd gnbv gy3t qojq")
                .step("287082", Instant.ofEpochSecond(59))).hasValue(1);
    }

    @Test
    void withoutAKeyNothingIsAccepted() {
        assertThat(new OperatorCode("").isSet()).isFalse();
        assertThat(new OperatorCode("").step("287082", Instant.ofEpochSecond(59))).isEmpty();
    }

    @Test
    void aShortOrWrongKeyStopsTheServer() {
        assertThatThrownBy(() -> new OperatorCode("GEZDGNBV")).isInstanceOf(IllegalStateException.class);
        assertThatThrownBy(() -> new OperatorCode("0".repeat(32))).isInstanceOf(IllegalStateException.class);
    }
}
