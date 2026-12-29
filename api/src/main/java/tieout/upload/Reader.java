package tieout.upload;

import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.stream.Collectors;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.http.client.ClientHttpRequestFactoryBuilder;
import org.springframework.boot.http.client.HttpClientSettings;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;
import org.springframework.web.multipart.MultipartFile;
import tieout.Problem;
import tools.jackson.databind.JsonNode;

/** 파일을 여는 서버. 형식은 worker/service/upload.py에 있다. */
@Component
public class Reader {

    /** 그 서버는 자리가 날 때까지 60초를 기다리고 한 건을 180초까지 검증한다. */
    private static final Duration TIMEOUT = Duration.ofSeconds(270);

    private final RestClient http;

    Reader(RestClient.Builder http, @Value("${tieout.reader-url}") String url) {
        this.http = http.baseUrl(url)
                .requestFactory(ClientHttpRequestFactoryBuilder.jdk()
                        .build(HttpClientSettings.defaults().withTimeouts(Duration.ofSeconds(5), TIMEOUT)))
                .build();
    }

    /**
     * 결과 JSON을 그대로 돌려준다. 파일을 잘못 골랐으면 400, 읽지 못했으면 422로 거절한다.
     *
     * @param giveBack 우리 쪽 문제로 검증하지 못했을 때 센 이용량을 되돌리는 일
     */
    public String verify(List<MultipartFile> files, Runnable giveBack) {
        return read(files, null, giveBack).get("result").toString();
    }

    /**
     * AI 분석에 동의한 파일. 물을 것이 남았으면 questions, 다 물었으면 result가 있다.
     *
     * @param answers 지금까지 받은 모델의 답
     */
    JsonNode analyze(List<MultipartFile> files, String answers, Runnable giveBack) {
        return read(files, answers, giveBack);
    }

    private JsonNode read(List<MultipartFile> files, String answers, Runnable giveBack) {
        JsonNode answer;
        try {
            answer = ask(files, answers == null ? null : answers.getBytes(StandardCharsets.UTF_8));
        } catch (Problem problem) {
            giveBack.run();
            throw problem;
        }
        if (answer.hasNonNull("failure")) {
            throw new Problem(answer.path("refused").asBoolean(false) ? HttpStatus.BAD_REQUEST
                    : HttpStatus.UNPROCESSABLE_CONTENT, answer.get("failure").asString());
        }
        return answer;
    }

    private JsonNode ask(List<MultipartFile> files, byte[] answers) {
        int extra = answers == null ? 0 : answers.length;
        try {
            return http.post().uri(answers == null ? "/verify" : "/analyze")
                    .contentType(MediaType.APPLICATION_OCTET_STREAM)
                    .contentLength(files.stream().mapToLong(MultipartFile::getSize).sum() + extra)
                    .header("X-Answers", String.valueOf(extra))
                    .header("X-Sizes", files.stream().map(file -> String.valueOf(file.getSize()))
                            .collect(Collectors.joining(",")))
                    // 파일을 이어 붙인 사본을 메모리에 더 만들지 않고 바로 흘려보낸다.
                    .body(out -> {
                        for (MultipartFile file : files) {
                            try (InputStream in = file.getInputStream()) {
                                in.transferTo(out);
                            }
                        }
                        if (answers != null) {
                            out.write(answers);
                        }
                    })
                    .retrieve()
                    .body(JsonNode.class);
        } catch (RestClientException e) {
            // 자리가 없거나 멈춘 것이다. 원래 예외에는 응답이 붙어 있어 넘기지 않는다.
            throw new Problem(HttpStatus.SERVICE_UNAVAILABLE,
                    "지금은 파일을 검증할 수 없습니다. 잠시 뒤 다시 시도해 주세요.");
        }
    }
}
