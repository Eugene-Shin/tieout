package tieout.connect;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.URI;
import java.time.Duration;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;
import org.apache.hc.client5.http.SystemDefaultDnsResolver;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

/** 앱이 적은 주소를 서버가 대신 열 때 열면 안 되는 곳. */
class AppAddressTest {

    @ParameterizedTest
    @ValueSource(strings = {"https://claude.ai/oauth/claude-code-client-metadata", "https://a.example.com/x/y.json"})
    void aDocumentAddressIsAccepted(String id) {
        assertThat(Apps.isDocumentAddress(id)).isTrue();
    }

    @ParameterizedTest
    @ValueSource(strings = {
        "http://example.com/a", "https://example.com", "https://example.com/", "https://example.com:8443/a",
        "https://user@example.com/a", "https://example.com/a?b", "https://example.com/a#b", "https://127.0.0.1/a",
        "https://localhost/a", "https://[::1]/a", "https://example.com/../a", "https://example.com/%2E%2e/a",
        "https://2130706433/a", "file:///etc/passwd", "https://example.com/a\n"})
    void anyOtherAddressIsNot(String id) {
        assertThat(Apps.isDocumentAddress(id)).isFalse();
    }

    @ParameterizedTest
    @ValueSource(strings = {
        "127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.0.1", "169.254.169.254", "0.0.0.0", "0.1.2.3", "100.64.0.1",
        "100.127.255.255", "192.0.0.1", "192.0.2.1", "198.18.0.1", "198.19.255.255", "198.51.100.7", "203.0.113.7",
        "224.0.0.1", "240.0.0.1", "255.255.255.255", "::1", "::", "fe80::1", "fc00::1", "fd00:ec2::254", "ff02::1",
        "::ffff:127.0.0.1", "64:ff9b::7f00:1", "2002:7f00:1::", "2001::1"})
    void addressesInsideAreClosed(String address) throws Exception {
        assertThat(PublicAddresses.isPublic(InetAddress.getByName(address))).isFalse();
    }

    @ParameterizedTest
    @ValueSource(strings = {
        "8.8.8.8", "100.63.0.1", "100.128.0.1", "172.32.0.1", "198.17.0.1", "198.20.0.1", "223.130.195.95",
        "2606:4700::1", "2001:4860:4860::8888"})
    void addressesOutsideAreOpen(String address) throws Exception {
        assertThat(PublicAddresses.isPublic(InetAddress.getByName(address))).isTrue();
    }

    @ParameterizedTest
    @ValueSource(strings = {"https://localhost/a", "https://127.0.0.1/a", "https://[::1]/a"})
    void theConnectionItselfIsRefused(String uri) {
        assertThatThrownBy(() -> new AppDocuments().fetch(URI.create(uri)))
                .isInstanceOf(IOException.class).hasMessageContaining("공개된 주소가 아님");
    }

    /** 접속을 허락한 곳이라도 옮겨 가라는 답, 큰 답, 느린 답은 받지 않는다. */
    @Test
    void aStrangeAnswerIsNotFollowed() throws Exception {
        HttpServer server = HttpServer.create(new InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0);
        AtomicInteger inside = new AtomicInteger();
        server.createContext("/moved", exchange -> {
            exchange.getResponseHeaders().add("Location", "/inside");
            exchange.sendResponseHeaders(302, -1);
        });
        server.createContext("/inside", exchange -> {
            inside.incrementAndGet();
            exchange.sendResponseHeaders(200, -1);
        });
        server.createContext("/text", exchange -> {
            exchange.getResponseHeaders().add("Content-Type", "text/plain; charset=utf-8");
            exchange.sendResponseHeaders(200, 0);
            exchange.getResponseBody().write('{');
            exchange.close();
        });
        server.createContext("/json", exchange -> {
            exchange.getResponseHeaders().add("Content-Type", "application/json; charset=utf-8");
            exchange.sendResponseHeaders(200, 0);
            exchange.getResponseBody().write('{');
            exchange.close();
        });
        server.createContext("/large", exchange -> {
            exchange.getResponseHeaders().add("Content-Type", "application/json");
            exchange.sendResponseHeaders(200, 0);
            exchange.getResponseBody().write(new byte[20_000]);
            exchange.close();
        });
        server.createContext("/slow", exchange -> {
            exchange.getResponseHeaders().add("Content-Type", "application/json");
            exchange.sendResponseHeaders(200, 0);
            try (var body = exchange.getResponseBody()) {
                for (int i = 0; i < 50; i++) {
                    body.write(' ');
                    body.flush();
                    Thread.sleep(100);
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        });
        try (var threads = Executors.newVirtualThreadPerTaskExecutor()) {
            server.setExecutor(threads);
            server.start();
            AppDocuments documents = new AppDocuments(new SystemDefaultDnsResolver(), Duration.ofMillis(500));
            URI json = URI.create("http://localhost:" + server.getAddress().getPort() + "/json");
            assertThat(documents.fetch(json)).containsExactly('{');
            for (String path : new String[] {"/moved", "/text", "/large", "/slow"}) {
                URI uri = URI.create("http://localhost:" + server.getAddress().getPort() + path);
                long start = System.nanoTime();
                assertThatThrownBy(() -> documents.fetch(uri)).as(path).isInstanceOf(IOException.class);
                assertThat(Duration.ofNanos(System.nanoTime() - start)).isLessThan(Duration.ofSeconds(3));
            }
            server.stop(0);
        }
        assertThat(inside).hasValue(0);
    }
}
