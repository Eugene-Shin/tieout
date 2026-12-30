package tieout.upload;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import tieout.AtOnce;
import tieout.Problem;
import tieout.connect.Connections.Access;
import tieout.upload.Drafts.Draft;
import tieout.upload.Drafts.State;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;
import tools.jackson.databind.node.ObjectNode;

class DraftsTest {

    private static final UUID ME = UUID.randomUUID();
    private static final Access APP = new Access(ME, "https://ai.example.com/a", "AI", Set.of("draft"));

    private final Time time = new Time();
    private final JsonMapper json = new JsonMapper();
    private final Drafts drafts = new Drafts(json, time);

    private static final class Time extends Clock {

        private Instant now = Instant.parse("2026-12-29T00:00:00Z");

        void pass(Duration duration) {
            now = now.plus(duration);
        }

        @Override
        public Instant instant() {
            return now;
        }

        @Override
        public ZoneId getZone() {
            return ZoneOffset.UTC;
        }

        @Override
        public Clock withZone(ZoneId zone) {
            return this;
        }
    }

    @Test
    void withoutPermissionOnlyNumbersAndKindsAreKept() throws Exception {
        String result = Files.readString(Path.of("../web/src/lib/sample.json"));
        UUID id = verified(false, result);
        String kept = drafts.findFor(APP, id).orElseThrow().result();
        JsonNode brief = json.readTree(kept);
        assertThat(brief.propertyNames()).containsExactlyInAnyOrder("counts", "kinds");
        assertThat(brief.path("counts").path("issues").asInt()).isEqualTo(7);
        assertThat(brief.path("kinds").valueStream().mapToInt(kind -> kind.path("count").asInt()).sum()).isEqualTo(7);
        assertThat(brief.path("kinds").path(0).propertyNames())
                .containsExactlyInAnyOrder("verdict", "group", "rule", "count");
        json.readTree(result).path("issues").forEach(issue -> {
            assertThat(kept).doesNotContain(issue.path("account").asString());
            assertThat(kept).doesNotContain(issue.path("periods").path(0).path("reported").asString());
        });
        // 일치와 검증 불가의 목록은 앱에 넘기지 않는 큰 값이라 보관하지 않는다.
        ObjectNode detailed = (ObjectNode) json.readTree(result);
        assertThat(detailed.remove("details")).isNotNull();
        assertThat(drafts.findFor(APP, verified(true, result)).orElseThrow().result()).isEqualTo(detailed.toString());
    }

    @Test
    void aLinkWorksOnceAndOnlyForItsAccount() {
        UUID id = drafts.open(APP).id();
        assertThat(drafts.find(UUID.randomUUID(), id)).isEmpty();
        assertThatThrownBy(() -> drafts.start(UUID.randomUUID(), id, true)).isInstanceOf(Problem.class);
        drafts.start(ME, id, false);
        assertThatThrownBy(() -> drafts.start(ME, id, true)).isInstanceOf(Problem.class);
        assertThat(drafts.find(ME, id).orElseThrow().detailed()).isFalse();
    }

    @Test
    void aLinkOpenedManyTimesAtOnceWorksOnce() throws InterruptedException {
        UUID id = drafts.open(APP).id();
        List<Object> answers = AtOnce.run(16, () -> {
            drafts.start(ME, id, false);
            return "started";
        });
        assertThat(answers).filteredOn("started"::equals).hasSize(1);
    }

    @Test
    void anotherAppOfTheSameAccountSeesNothing() {
        UUID id = verified(true, "{}");
        assertThat(drafts.findFor(new Access(ME, "https://other.example.com/a", "AI", Set.of("draft")), id)).isEmpty();
    }

    @Test
    void linksAndResultsAreForgottenInTime() {
        UUID link = drafts.open(APP).id();
        time.pass(Drafts.LINK_KEPT);
        assertThatThrownBy(() -> drafts.start(ME, link, false)).isInstanceOf(Problem.class);
        UUID done = verified(true, "{}");
        time.pass(Drafts.RESULT_KEPT.minusSeconds(1));
        assertThat(drafts.findFor(APP, done)).isPresent();
        time.pass(Duration.ofSeconds(1));
        assertThat(drafts.findFor(APP, done)).isEmpty();
    }

    @Test
    void aResultIsNotKeptAfterTheAppIsRemoved() {
        UUID id = drafts.open(APP).id();
        drafts.start(ME, id, true);
        drafts.remove(ME, APP.app());
        drafts.finish(id, "{}");
        assertThat(drafts.findFor(APP, id)).isEmpty();
        UUID other = verified(true, "{}");
        drafts.removeAll(ME);
        assertThat(drafts.findFor(APP, other)).isEmpty();
    }

    @Test
    void whatIsKeptHasALimit() {
        for (int i = 0; i < Drafts.MAX_LINKS; i++) {
            drafts.open(APP);
        }
        assertThatThrownBy(() -> drafts.open(APP)).isInstanceOf(Problem.class);
        time.pass(Drafts.LINK_KEPT);
        String large = "{\"a\":\"" + "x".repeat(Drafts.MAX_KEPT / 2 - 8) + "\"}";
        UUID first = verified(true, large);
        time.pass(Duration.ofSeconds(1));
        UUID second = verified(true, large);
        time.pass(Duration.ofSeconds(1));
        UUID third = verified(true, large);
        assertThat(drafts.findFor(APP, first)).isEmpty();
        assertThat(drafts.findFor(APP, second).map(Draft::state)).contains(State.DONE);
        assertThat(drafts.findFor(APP, third).map(Draft::state)).contains(State.DONE);
    }

    private UUID verified(boolean detailed, String result) {
        UUID id = drafts.open(APP).id();
        drafts.start(ME, id, detailed);
        drafts.finish(id, result);
        return id;
    }
}
