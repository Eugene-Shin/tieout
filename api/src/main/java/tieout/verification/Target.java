package tieout.verification;

import jakarta.validation.constraints.AssertTrue;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import tieout.ReportType;

/** 검증할 공시 하나. 접수번호만 적거나, 회사와 사업연도와 보고서를 적는다. withModel은 AI 분석까지 할지이고, 적지 않으면 하지 않는다. */
public record Target(
        @Pattern(regexp = "\\d{14}", message = "접수번호는 숫자 14자리입니다.") String rceptNo,
        @Size(max = 100) String company,
        @Pattern(regexp = "\\d{8}") String corpCode,
        @Min(2011) @Max(2100) Integer year,
        ReportType report,
        Boolean withModel) {

    @AssertTrue
    boolean isComplete() {
        return rceptNo != null || (company != null && !company.isBlank() && year != null && report != null);
    }

    public boolean wantsModel() {
        return Boolean.TRUE.equals(withModel);
    }
}
