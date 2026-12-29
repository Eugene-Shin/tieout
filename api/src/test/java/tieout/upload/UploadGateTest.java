package tieout.upload;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockFilterChain;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;

class UploadGateTest {

    private final UploadGate gate = new UploadGate();

    @Test
    void onlyAFewFilesAreReceivedAtOnce() throws Exception {
        AtomicInteger received = new AtomicInteger();
        assertThat(nested("Multipart/form-data; boundary=x", received, 10)).isEqualTo(503);
        assertThat(received).hasValue(4);
        // 앞의 요청이 끝나면 다시 받는다.
        received.set(0);
        assertThat(nested("multipart/form-data; boundary=x", received, 1)).isEqualTo(200);
        assertThat(nested("application/json", received, 10)).isEqualTo(200);
    }

    /** 앞의 요청이 끝나기 전에 다음 요청을 보내기를 되풀이한다. 가장 늦게 보낸 요청의 답. */
    private int nested(String type, AtomicInteger received, int left) throws Exception {
        MockHttpServletRequest request = new MockHttpServletRequest("POST", "/api/verifications");
        request.setContentType(type);
        MockHttpServletResponse response = new MockHttpServletResponse();
        int[] last = new int[1];
        gate.doFilter(request, response, new MockFilterChain() {
            @Override
            public void doFilter(jakarta.servlet.ServletRequest r, jakarta.servlet.ServletResponse s) {
                received.incrementAndGet();
                try {
                    last[0] = left > 1 ? nested(type, received, left - 1) : 200;
                } catch (Exception e) {
                    throw new IllegalStateException(e);
                }
            }
        });
        return last[0] == 0 ? response.getStatus() : last[0];
    }
}
