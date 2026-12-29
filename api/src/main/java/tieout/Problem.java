package tieout;

import org.springframework.http.HttpStatus;
import org.springframework.web.ErrorResponseException;

/** 화면에 그대로 보여 주는 문장으로 요청을 거절한다. */
public final class Problem extends ErrorResponseException {

    private static final long serialVersionUID = 1L;

    public Problem(HttpStatus status, String detail) {
        super(status);
        setDetail(detail);
    }
}
