package tieout.upload;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.IntFunction;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockFilterChain;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;

class UploadGateTest {

    private final UploadGate gate = new UploadGate();
    /** 남은 요청 수마다 보내는 주소. 처음에는 모두 다르다. */
    private IntFunction<String> address = left -> "10.0.1." + left;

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

    @Test
    void oneAddressDoesNotTakeEveryPlace() throws Exception {
        AtomicInteger received = new AtomicInteger();
        address = left -> "10.0.0.1";
        assertThat(nested("multipart/form-data; boundary=x", received, 3)).isEqualTo(503);
        assertThat(received).hasValue(2);
        // 한 주소가 막혀도 다른 주소는 받는다.
        received.set(0);
        address = left -> left > 1 ? "10.0.0.1" : "10.0.0.2";
        assertThat(nested("multipart/form-data; boundary=x", received, 3)).isEqualTo(200);
        assertThat(received).hasValue(3);
        // 앞의 요청이 끝나면 같은 주소도 다시 받는다.
        address = left -> "10.0.0.1";
        assertThat(nested("multipart/form-data; boundary=x", received, 2)).isEqualTo(200);
    }

    /** 앞의 요청이 끝나기 전에 다음 요청을 보내기를 되풀이한다. 가장 늦게 보낸 요청의 답. */
    private int nested(String type, AtomicInteger received, int left) throws Exception {
        MockHttpServletRequest request = new MockHttpServletRequest("POST", "/api/verifications");
        request.setContentType(type);
        request.setRemoteAddr(address.apply(left));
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
