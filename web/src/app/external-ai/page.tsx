import type { Metadata } from "next";
import Link from "next/link";
import { EMAIL, SITE } from "@/lib/operator";

export const metadata: Metadata = {
  title: "외부 AI 연결",
  description: "Claude 같은 외부 AI 서비스에 Tieout을 연결해 대화에서 공시 금액을 검증하는 방법과 쓸 수 있는 기능, 전달되는 정보를 안내합니다.",
  alternates: { canonical: "/external-ai" },
};

const TOOLS = [
  ["verify_filing", "공시 검증 요청", "검증 실행", "회사 이름과 사업연도 또는 접수번호로 검증을 맡깁니다.", "Queue a check of a filing, by company and fiscal year or by receipt number."],
  ["get_findings", "지적사항 조회", "", "검증이 끝났는지와 맞지 않는 금액의 목록을 봅니다.", "Get the status and the list of amounts that do not match."],
  ["explain_finding", "지적사항 근거", "", "지적사항 하나의 계산식, 원문 위치, 근거 규칙을 봅니다.", "Get the recalculation, source location and rule behind one finding."],
  ["coverage", "검증 범위", "", "규칙별로 일치한 수와 검증하지 못한 항목의 이유를 봅니다.", "See how many checks matched per rule, and what could not be checked and why."],
  ["comparison_table", "대조표", "", "주요 계정과목의 금액이 표, 주석, 감사보고서, XBRL과 맞는지 봅니다.", "Compare main accounts across statements, notes, the audit report and XBRL."],
  ["list_rules", "검증 규칙 목록", "", "검증에 쓰는 규칙과 공식 출처를 봅니다.", "List the rules in use and their official sources."],
  ["list_verifications", "내 검증 목록", "결과 보기", "내 계정으로 요청한 검증을 봅니다.", "List the checks requested by your account."],
  ["verify_draft", "공시 전 파일 올리기 링크", "공시 전 파일 검증", "아직 제출하지 않은 파일을 브라우저에서 직접 올릴 링크를 받습니다.", "Get a one-time link to upload an unfiled document in your browser."],
];

const EXAMPLES = [
  ["삼성전자 2025년 사업보고서의 금액이 서로 맞는지 검증해 줘.", "Check whether the amounts in Samsung Electronics' 2025 annual report agree with each other."],
  ["접수번호 20250311001085의 지적사항을 보여 주고, 첫 번째 지적의 계산식과 근거 규칙을 설명해 줘.", "Show the findings for filing 20250311001085, then explain the calculation and rule behind the first one."],
  ["같은 공시에서 검증하지 못한 항목과 그 이유를 정리해 줘.", "Summarize what could not be checked in that filing, and why."],
];

export default function Page() {
  return (
    <main className="wrap page">
      <div className="narrow terms guide">
        <h1 className="page-title">외부 AI 연결</h1>
        <p>
          Claude처럼 MCP(외부 AI 서비스가 다른 서비스의 기능을 쓰는 표준 방식)를 지원하는 서비스에 Tieout을 연결하면, 대화에서 상장사 공시의 금액을 검증하고 결과를 볼 수
          있습니다. <a href="#english">English</a>
        </p>
        <h2>연결 주소</h2>
        <p>
          <code>{SITE}/mcp</code>
        </p>
        <h2>필요한 것</h2>
        <ul>
          <li>Tieout 계정. 네이버, 카카오, Google 계정으로 만들 수 있고 무료입니다.</li>
          <li>유럽경제지역, 스위스, 영국에서는 이용할 수 없습니다.</li>
        </ul>
        <h2>Claude에 연결하기</h2>
        <ol>
          <li>Claude에서 사용자 지정(Customize) &gt; 커넥터(Connectors)를 엽니다.</li>
          <li>커스텀 커넥터 추가(Add custom connector)를 누르고 위의 연결 주소를 넣습니다.</li>
          <li>연결(Connect)을 누르면 Tieout이 열립니다. 로그인하고, 허용할 일을 고른 뒤 동의합니다.</li>
          <li>대화에서 아래 예시처럼 요청합니다.</li>
        </ol>
        <p>Team과 Enterprise 요금제에서는 조직의 소유자가 먼저 커넥터를 추가해야 합니다.</p>
        <h2>요청 예시</h2>
        <ul>
          {EXAMPLES.map(([korean]) => (
            <li key={korean}>{korean}</li>
          ))}
        </ul>
        <h2>쓸 수 있는 기능</h2>
        <div className="legal-table">
          <table>
            <thead>
              <tr>
                <th scope="col">기능</th>
                <th scope="col">하는 일</th>
                <th scope="col">필요한 권한</th>
              </tr>
            </thead>
            <tbody>
              {TOOLS.map(([id, name, scope, note]) => (
                <tr key={id}>
                  <th scope="row">{name}</th>
                  <td>{note}</td>
                  <td>{scope || "연결만 하면 됨"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <h2>결과를 볼 때</h2>
        <ul>
          <li>“오류”만 확정된 판정입니다. “불일치 가능성”과 “검토 필요”는 사람이 원문을 확인해야 합니다.</li>
          <li>지적사항이 없어도 검증하지 못한 항목이 있을 수 있습니다. 검증 범위를 함께 확인하세요.</li>
          <li>외부 AI 서비스가 요약한 내용은 틀릴 수 있습니다. 답에 있는 링크로 Tieout의 결과를 확인하세요.</li>
        </ul>
        <h2>이용량</h2>
        <p>웹과 같은 하루 이용량을 씁니다. 남은 수는 계정 화면에서 볼 수 있습니다. 저장된 결과를 조회하는 것은 이용량에 들지 않습니다.</p>
        <h2>전달되는 정보와 연결 해제</h2>
        <ul>
          <li>허용한 범위의 검증 목록과 검증 결과가 외부 AI 서비스에 전달됩니다. 계정 변경과 삭제는 외부 AI 서비스에서 할 수 없습니다.</li>
          <li>공시 전 파일은 외부 AI 서비스에 전달되지 않습니다. 금액과 근거는 파일을 올릴 때 허용한 경우에만 전달됩니다.</li>
          <li>
            연결은 <Link href="/account">계정</Link> 화면에서 언제든 해제할 수 있습니다. 자세한 내용은 <Link href="/privacy">개인정보 처리방침</Link>과{" "}
            <Link href="/terms">이용약관</Link> 제10조의2에 있습니다.
          </li>
        </ul>
        <h2>연결되지 않을 때</h2>
        <ul>
          <li>연결 요청이 끝났다고 나오면 외부 AI 서비스에서 연결을 다시 시작하세요.</li>
          <li>권한이 없다고 나오면 연결을 해제한 뒤 다시 연결하면서 필요한 일을 허용하세요.</li>
          <li>
            그래도 되지 않으면 <a href={`mailto:${EMAIL}`}>{EMAIL}</a>로 알려 주세요.
          </li>
        </ul>
        <section id="english" lang="en">
          <h2>Connect Tieout to Claude</h2>
          <p>
            Tieout recalculates the amounts in filings by Korean listed companies (DART) and shows where the financial statements, notes, audit report and XBRL data do not agree. Every
            finding comes with the source location, the calculation and the rule it is based on. Results are in Korean.
          </p>
          <h3>Set up</h3>
          <ol>
            <li>
              In Claude, open Customize &gt; Connectors, select Add custom connector and enter <code>{SITE}/mcp</code>.
            </li>
            <li>Select Connect. Sign in to Tieout with Naver, Kakao or Google. A new account is free.</li>
            <li>Choose what to allow, agree to the data transfer, and return to Claude.</li>
          </ol>
          <p>On Team and Enterprise plans, an Owner adds the connector first. Tieout is not available in the EEA, Switzerland or the UK.</p>
          <h3>Example prompts</h3>
          <ul>
            {EXAMPLES.map(([, english]) => (
              <li key={english}>{english}</li>
            ))}
          </ul>
          <h3>Tools</h3>
          <ul>
            {TOOLS.map(([id, , , , english]) => (
              <li key={id}>
                {id}: {english}
              </li>
            ))}
          </ul>
          <h3>Reading the results</h3>
          <ul>
            <li>오류 (error) is a confirmed mismatch. 불일치 가능성 (possible mismatch) and 검토 필요 (needs review) should be checked by a person.</li>
            <li>No findings does not mean no errors. Use coverage to see what could not be checked.</li>
          </ul>
          <h3>Data and support</h3>
          <p>
            Claude receives only the check list and results you allow. Unfiled documents are uploaded in your browser and are never sent to Claude. Disconnect at any time from your Tieout{" "}
            <Link href="/account">account page</Link>. See the <Link href="/privacy">privacy policy</Link> (Korean), or write to <a href={`mailto:${EMAIL}`}>{EMAIL}</a>.
          </p>
        </section>
      </div>
    </main>
  );
}
