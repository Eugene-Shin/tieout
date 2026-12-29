package tieout.connect;

import java.io.IOException;
import java.net.URI;
import java.time.Duration;
import java.util.Locale;
import org.apache.hc.client5.http.DnsResolver;
import org.apache.hc.client5.http.classic.methods.HttpGet;
import org.apache.hc.client5.http.config.ConnectionConfig;
import org.apache.hc.client5.http.config.RequestConfig;
import org.apache.hc.client5.http.impl.classic.CloseableHttpClient;
import org.apache.hc.client5.http.impl.classic.HttpClients;
import org.apache.hc.client5.http.impl.io.PoolingHttpClientConnectionManagerBuilder;
import org.apache.hc.core5.util.Timeout;
import org.springframework.stereotype.Component;

/** 앱이 올려 둔 설명 문서(OAuth Client ID Metadata Document)를 받는다. */
@Component
class AppDocuments {

    /** 초안이 권하는 크기는 5KB다. */
    private static final int MAX_BYTES = 10_000;

    private final Duration deadline;
    private final CloseableHttpClient http;

    AppDocuments() {
        this(new PublicAddresses(), Duration.ofSeconds(8));
    }

    AppDocuments(DnsResolver addresses, Duration deadline) {
        this.deadline = deadline;
        this.http = HttpClients.custom()
                .setConnectionManager(PoolingHttpClientConnectionManagerBuilder.create()
                        .setDnsResolver(addresses)
                        .setDefaultConnectionConfig(ConnectionConfig.custom()
                                .setConnectTimeout(Timeout.ofSeconds(3))
                                .setSocketTimeout(Timeout.ofSeconds(5))
                                .build())
                        .build())
                .setDefaultRequestConfig(RequestConfig.custom().setResponseTimeout(Timeout.ofSeconds(5)).build())
                // 옮겨 간 곳을 따라가면 client_id와 다른 곳의 문서를 믿게 된다.
                .disableRedirectHandling()
                .disableAutomaticRetries()
                .disableCookieManagement()
                .disableContentCompression()
                .build();
    }

    /** 주소는 부르기 전에 확인한다(Apps.isDocumentAddress). */
    byte[] fetch(URI uri) throws IOException {
        HttpGet get = new HttpGet(uri);
        get.setHeader("Accept", "application/json");
        // 조금씩 천천히 보내 연결을 붙들지 못하게 한다.
        Thread watch = Thread.startVirtualThread(() -> {
            try {
                Thread.sleep(deadline);
                get.abort();
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        });
        try {
            return http.execute(get, response -> {
                if (response.getCode() != 200 || response.getEntity() == null) {
                    throw new IOException("설명 문서가 없음: " + response.getCode());
                }
                if (!isJson(response.getEntity().getContentType())) {
                    // 남이 올린 글을 보여 주는 사이트의 파일이 그 사이트의 앱인 척하지 못하게 한다.
                    throw new IOException("설명 문서가 JSON이 아님");
                }
                byte[] content = response.getEntity().getContent().readNBytes(MAX_BYTES + 1);
                if (content.length > MAX_BYTES) {
                    get.abort();
                    throw new IOException("설명 문서가 너무 큼");
                }
                return content;
            });
        } finally {
            watch.interrupt();
        }
    }

    private static boolean isJson(String type) {
        if (type == null) {
            return false;
        }
        String name = type.split(";", 2)[0].strip().toLowerCase(Locale.ROOT);
        return "application/json".equals(name) || name.startsWith("application/") && name.endsWith("+json");
    }
}
