package tieout.upload;

import java.io.InputStream;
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

    /** 그 서버는 한 건을 180초까지 검증한다. */
    private static final Duration TIMEOUT = Duration.ofSeconds(200);

    private final RestClient http;

    Reader(RestClient.Builder http, @Value("${tieout.reader-url}") String url) {
        this.http = http.baseUrl(url)
                .requestFactory(ClientHttpRequestFactoryBuilder.jdk()
                        .build(HttpClientSettings.defaults().withTimeouts(Duration.ofSeconds(5), TIMEOUT)))
                .build();
    }

    /** 결과 JSON을 그대로 돌려준다. */
    public String verify(List<MultipartFile> files) {
        JsonNode answer = ask(files);
        if (answer.hasNonNull("failure")) {
            throw new Problem(HttpStatus.UNPROCESSABLE_CONTENT, answer.get("failure").asString());
        }
        return answer.get("result").toString();
    }

    private JsonNode ask(List<MultipartFile> files) {
        try {
            return http.post().uri("/verify")
                    .contentType(MediaType.APPLICATION_OCTET_STREAM)
                    .contentLength(files.stream().mapToLong(MultipartFile::getSize).sum())
                    .header("X-Sizes", files.stream().map(file -> String.valueOf(file.getSize()))
                            .collect(Collectors.joining(",")))
                    // 파일을 이어 붙인 사본을 메모리에 더 만들지 않고 바로 흘려보낸다.
                    .body(out -> {
                        for (MultipartFile file : files) {
                            try (InputStream in = file.getInputStream()) {
                                in.transferTo(out);
                            }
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
