package tieout.verification;

/** 정기보고서의 종류. 워커의 worker/service/filing.py와 이름이 같아야 한다. */
public enum ReportType {
    ANNUAL("사업보고서"),
    HALF("반기보고서"),
    Q1("1분기보고서"),
    Q3("3분기보고서");

    private final String title;

    ReportType(String title) {
        this.title = title;
    }

    String title() {
        return title;
    }
}
