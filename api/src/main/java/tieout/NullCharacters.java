package tieout;

import java.sql.SQLException;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.http.HttpStatus;
import org.springframework.http.ProblemDetail;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

/** PostgreSQL은 글에 NUL 문자가 있으면 받지 않는다. 서버의 장애(500)가 아니라 잘못된 요청으로 답한다. */
@RestControllerAdvice
class NullCharacters {

    /** character_not_in_repertoire. */
    private static final String REFUSED = "22021";

    @ExceptionHandler
    ProblemDetail refuse(DataIntegrityViolationException error) {
        if (error.getMostSpecificCause() instanceof SQLException cause && REFUSED.equals(cause.getSQLState())) {
            return ProblemDetail.forStatusAndDetail(HttpStatus.BAD_REQUEST, "쓸 수 없는 문자가 들어 있습니다.");
        }
        throw error;
    }
}
