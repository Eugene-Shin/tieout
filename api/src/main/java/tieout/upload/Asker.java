package tieout.upload;

import java.time.Duration;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.http.client.ClientHttpRequestFactoryBuilder;
import org.springframework.boot.http.client.HttpClientSettings;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;
import tieout.Problem;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/** 공시 전 파일에서 뽑은 질문을 모델에 묻는 서버. 형식은 worker/service/draft.py에 있다. */
@Component
public class Asker {

    private static final Logger LOGGER = LoggerFactory.getLogger(Asker.class);

    private final RestClient http;
    private final JsonMapper json;
    private final boolean isOpen;

    Asker(RestClient.Builder http, JsonMapper json, @Value("${tieout.asker-url}") String url,
            @Value("${tieout.draft-analysis}") boolean isOpen) {
        this.json = json;
        this.isOpen = isOpen;
        this.http = http.baseUrl(url)
                .requestFactory(ClientHttpRequestFactoryBuilder.jdk().build(HttpClientSettings.defaults()
                        .withTimeouts(Duration.ofSeconds(5), Duration.ofSeconds(30))))
                .build();
    }

    /**
     * 질문을 맡긴다.
     *
     * @param known 답을 받은 뒤 더 물을 것이 생긴 분석. 처음이면 null
     * @param file 같은 파일인지 알아보는 값
     */
    UUID ask(UUID account, UUID known, String file, JsonNode questions) {
        Map<String, Object> body = known == null ? Map.of("file", file, "questions", questions)
                : Map.of("file", file, "questions", questions, "id", known);
        return call(HttpMethod.POST, account, "/drafts", body)
                .map(made -> UUID.fromString(made.get("id").asString()))
                .orElseThrow(Asker::ended);
    }

    /** 이 계정이 맡긴 분석. */
    Optional<JsonNode> current(UUID account) {
        return call(HttpMethod.GET, account, "/drafts", null).filter(found -> found.has("id"));
    }

    JsonNode status(UUID account, UUID id) {
        return call(HttpMethod.GET, account, "/drafts/" + id, null).orElseThrow(Asker::ended);
    }

    /** 다 묻지 않았으면 없는 것으로 답한다. */
    String answers(UUID account, UUID id) {
        return call(HttpMethod.GET, account, "/drafts/" + id + "/answers", null).orElseThrow(Asker::ended).toString();
    }

    void again(UUID account, UUID id) {
        call(HttpMethod.POST, account, "/drafts/" + id + "/again", null).orElseThrow(Asker::ended);
    }

    /** 이미 없어도 된다. */
    void forget(UUID account, UUID id) {
        call(HttpMethod.DELETE, account, "/drafts/" + id, null);
    }

    /** 로그아웃하거나 계정을 지울 때 부른다. 닿지 않아도 정한 시간이 지나면 지워진다. */
    public void forgetAll(UUID account) {
        if (!isOpen) {
            return;
        }
        try {
            call(HttpMethod.DELETE, account, "/drafts", null);
        } catch (Problem problem) {
            LOGGER.warn("맡긴 분석을 지우지 못함");
        }
    }

    private Optional<JsonNode> call(HttpMethod method, UUID account, String path, Object body) {
        try {
            RestClient.RequestBodySpec request = http.method(method)
                    .uri(uri -> uri.path(path).queryParam("owner", account).build());
            if (body != null) {
                // 객체로 주면 크기를 적지 않고 보내는데, 받는 쪽은 크기가 있어야 읽는다.
                request.contentType(MediaType.APPLICATION_JSON).body(json.writeValueAsBytes(body));
            }
            return Optional.ofNullable(request.retrieve().body(JsonNode.class));
        } catch (HttpClientErrorException.NotFound e) {
            return Optional.empty();
        } catch (HttpClientErrorException.Conflict e) {
            throw new Problem(HttpStatus.CONFLICT, "이미 AI로 분석하고 있는 파일이 있습니다. "
                    + "그만둔 뒤에 다시 시도해 주세요.");
        } catch (RestClientException e) {
            // 원래 예외에는 질문이 붙어 있을 수 있어 넘기지 않는다.
            throw new Problem(HttpStatus.SERVICE_UNAVAILABLE,
                    "지금은 AI 분석을 할 수 없습니다. 잠시 뒤 다시 시도해 주세요.");
        }
    }

    private static Problem ended() {
        return new Problem(HttpStatus.NOT_FOUND, "분석이 끝났거나 시간이 지났습니다. 처음부터 다시 시도해 주세요.");
    }
}
