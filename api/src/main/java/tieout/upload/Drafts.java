package tieout.upload;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.Comparator;
import java.util.HashMap;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.stream.Collectors;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import tieout.Problem;
import tieout.connect.Connections.Access;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;
import tools.jackson.databind.node.ArrayNode;
import tools.jackson.databind.node.ObjectNode;

/**
 * 다른 앱이 부탁한 공시 전 파일. 앱에는 올리는 링크만 주고, 파일은 이용자가 그 링크에서 직접 올린다.
 *
 * <p>파일은 여기에 오지 않는다. 결과도 DB나 디스크에 쓰지 않고 메모리에만 두었다가 지운다. 이용자가 자세한
 * 결과를 보내도 된다고 하지 않았으면 수와 종류만 남긴다. API 서버는 한 대이고, 다시 켜면 모두 사라진다.
 */
@Component
public class Drafts {

    static final Duration LINK_KEPT = Duration.ofMinutes(15);
    static final Duration RESULT_KEPT = Duration.ofMinutes(30);
    static final int MAX_LINKS = 5;
    /** 보관하는 결과를 모두 더한 크기(글자). 넘으면 오래된 것부터 지운다. */
    static final int MAX_KEPT = 30_000_000;

    private final JsonMapper json;
    private final Clock clock;
    private final Map<UUID, Draft> drafts = new HashMap<>();

    @Autowired
    Drafts(JsonMapper json) {
        this(json, Clock.systemUTC());
    }

    Drafts(JsonMapper json, Clock clock) {
        this.json = json;
        this.clock = clock;
    }

    public enum State {
        WAITING, RUNNING, DONE, FAILED
    }

    /**
     * 올리기 링크 하나.
     *
     * @param app 링크를 부탁한 앱. 이 앱만 결과를 볼 수 있다
     * @param expires 이때 지운다
     * @param detailed 금액과 근거까지 앱에 보내도 된다고 이용자가 골랐는지
     * @param result detailed가 아니면 수와 종류만 있다
     */
    public record Draft(UUID id, UUID account, String app, String appName, Instant expires, State state,
            boolean detailed, String result, String failure) {

        private Draft with(Instant until, State next, boolean detail, String found, String why) {
            return new Draft(id, account, app, appName, until, next, detail, found, why);
        }
    }

    /** 새 링크를 만든다. */
    public synchronized Draft open(Access access) {
        forgetExpired();
        if (drafts.values().stream().filter(draft -> draft.account().equals(access.account())
                && draft.state() == State.WAITING).count() >= MAX_LINKS) {
            throw new Problem(HttpStatus.TOO_MANY_REQUESTS,
                    "아직 쓰지 않은 올리기 링크가 많습니다. 앞서 받은 링크를 쓰거나 15분 뒤에 다시 시도해 주세요.");
        }
        Draft draft = new Draft(UUID.randomUUID(), access.account(), access.app(), access.appName(),
                clock.instant().plus(LINK_KEPT), State.WAITING, false, null, null);
        drafts.put(draft.id(), draft);
        return draft;
    }

    /** 앱이 묻는 것. 같은 계정이라도 다른 앱이 부탁한 것은 없는 것과 같다. */
    public synchronized Optional<Draft> findFor(Access access, UUID id) {
        return find(access.account(), id).filter(draft -> draft.app().equals(access.app()));
    }

    /** 링크를 연 사람이 묻는 것. */
    synchronized Optional<Draft> find(UUID account, UUID id) {
        forgetExpired();
        return Optional.ofNullable(drafts.get(id)).filter(draft -> draft.account().equals(account));
    }

    /** 링크를 쓴다. 한 번만 된다. */
    synchronized void start(UUID account, UUID id, boolean detailed) {
        Draft draft = find(account, id).filter(found -> found.state() == State.WAITING).orElseThrow(Drafts::ended);
        drafts.put(id, draft.with(clock.instant().plus(RESULT_KEPT), State.RUNNING, detailed, null, null));
    }

    static Problem ended() {
        return new Problem(HttpStatus.NOT_FOUND, "이미 썼거나 시간이 지난 링크입니다. 외부 AI 서비스에서 새 링크를 받아 주세요.");
    }

    /** 검증을 시작하지 못했다. 같은 링크로 다시 올릴 수 있다. */
    synchronized void release(UUID id) {
        drafts.computeIfPresent(id, (key, draft) ->
                draft.with(clock.instant().plus(LINK_KEPT), State.WAITING, false, null, null));
    }

    synchronized void finish(UUID id, String result) {
        // 그사이 연결을 해제했거나 계정을 지웠으면 남기지 않는다.
        drafts.computeIfPresent(id, (key, draft) -> draft.with(clock.instant().plus(RESULT_KEPT), State.DONE,
                draft.detailed(), draft.detailed() ? withoutDetails(result) : brief(result), null));
        while (kept() > MAX_KEPT) {
            drafts.values().stream().filter(draft -> draft.result() != null)
                    .min(Comparator.comparing(Draft::expires))
                    .ifPresent(oldest -> drafts.remove(oldest.id()));
        }
    }

    synchronized void fail(UUID id, String failure) {
        drafts.computeIfPresent(id, (key, draft) ->
                draft.with(clock.instant().plus(RESULT_KEPT), State.FAILED, false, null, failure));
    }

    public synchronized void removeAll(UUID account) {
        drafts.values().removeIf(draft -> draft.account().equals(account));
    }

    public synchronized void remove(UUID account, String app) {
        drafts.values().removeIf(draft -> draft.account().equals(account) && draft.app().equals(app));
    }

    @Scheduled(fixedRate = 60_000)
    synchronized void forgetExpired() {
        Instant now = clock.instant();
        drafts.values().removeIf(draft -> !draft.expires().isAfter(now));
    }

    private long kept() {
        return drafts.values().stream().filter(draft -> draft.result() != null)
                .mapToLong(draft -> draft.result().length()).sum();
    }

    /** 일치와 검증 불가의 목록은 앱에 넘기지 않는 큰 값이라 보관하지 않는다. */
    private String withoutDetails(String result) {
        ObjectNode kept = (ObjectNode) json.readTree(result);
        kept.remove("details");
        return kept.toString();
    }

    /** 지적사항과 검증 불가의 수, 지적사항의 종류. 회사, 계정 이름, 금액, 위치는 넣지 않는다. */
    private String brief(String result) {
        JsonNode full = json.readTree(result);
        ObjectNode brief = json.createObjectNode();
        ObjectNode counts = brief.putObject("counts");
        for (String name : new String[] {"issues", "errors", "unverifiable"}) {
            counts.put(name, full.path("counts").path(name).asInt());
        }
        ArrayNode kinds = brief.putArray("kinds");
        full.path("issues").valueStream()
                .collect(Collectors.groupingBy(issue -> new Kind(issue.path("verdict").asString(""),
                        issue.path("group").asString(""), issue.path("rule").asString("")), Collectors.counting()))
                .entrySet().stream()
                .sorted(Map.Entry.comparingByKey(Comparator.comparing(Kind::toString)))
                .forEach(entry -> kinds.addObject().put("verdict", entry.getKey().verdict())
                        .put("group", entry.getKey().group()).put("rule", entry.getKey().rule())
                        .put("count", entry.getValue()));
        return brief.toString();
    }

    private record Kind(String verdict, String group, String rule) {
    }
}
