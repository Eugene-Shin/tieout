import type { Metadata } from "next";
import { EFFECTIVE, EMAIL, OPERATOR, PHONE } from "@/lib/operator";

export const metadata: Metadata = { title: "개인정보 처리방침" };

export default function Page() {
  return (
    <main className="wrap page">
      <div className="narrow terms">
        <h1 className="page-title">개인정보 처리방침</h1>
        <p>시행일: {EFFECTIVE}</p>
        <p>{OPERATOR}(이하 “운영자”)은 Tieout(이하 “서비스”)을 운영하면서 개인정보를 다음과 같이 처리합니다.</p>
        <h2>먼저 알아 둘 내용</h2>
        <ul>
          <li>
            <b>이름, 이메일, 전화번호를 받지 않습니다.</b> 로그인할 때 로그인 서비스가 정한 식별자만 받습니다.
          </li>
          <li>
            <b>서버는 호주 시드니에 있습니다.</b> 서비스를 이용하면 아래에 적은 정보가 호주에 저장됩니다. (6번)
          </li>
          <li>
            <b>AI 분석을 하면 분석에 필요한 내용이 Google로 전송됩니다.</b> 공시 전 파일은 파일마다 따로 동의할 때만 전송합니다. (4번, 6번)
          </li>
          <li>
            <b>올린 파일은 검증이 끝나면 바로 삭제합니다.</b> (3번)
          </li>
        </ul>
        <h2>1. 처리하는 개인정보와 목적</h2>
        <h3>동의 없이 처리하는 개인정보</h3>
        <p>서비스를 제공하는 데 필요하거나 법에서 허용하는 다음 정보는 동의를 따로 받지 않고 처리합니다.</p>
        <div className="legal-table">
          <table>
            <thead>
              <tr>
                <th scope="col">언제</th>
                <th scope="col">항목</th>
                <th scope="col">목적</th>
                <th scope="col">근거 (개인정보 보호법)</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th scope="row">로그인</th>
                <td>로그인 서비스의 종류와 이용자 식별자, 암호화한 연결 해제용 토큰, 세션 정보</td>
                <td>회원 구분, 로그인 유지, 계정 삭제 때 연결 해제</td>
                <td>제15조제1항제4호 (계약의 이행)</td>
              </tr>
              <tr>
                <th scope="row">동의</th>
                <td>동의한 계정, 시각, 종류(이용약관, 파일 AI 분석), 문구의 버전</td>
                <td>동의한 사실의 확인</td>
                <td>제15조제1항제4호·제6호 (계약의 이행, 정당한 이익)</td>
              </tr>
              <tr>
                <th scope="row">검증과 분석</th>
                <td>요청한 공시, 검증 목록, 요청 시각, 이용 횟수</td>
                <td>결과와 목록 제공, 이용 한도 적용</td>
                <td>제15조제1항제4호 (계약의 이행)</td>
              </tr>
              <tr>
                <th scope="row">공시 전 파일 검증</th>
                <td>올린 파일과 그 안에 들어 있을 수 있는 개인정보</td>
                <td>이용자가 요청한 검증</td>
                <td>제15조제1항제4호·제6호 (계약의 이행, 정당한 이익)</td>
              </tr>
              <tr>
                <th scope="row">접속</th>
                <td>
                  IP 주소(접속한 지역을 확인할 때만 쓰고 저장하지 않음), IP 주소를 알아볼 수 없게 바꾼 값, 방문 구분 쿠키, 계정 식별자를 알아볼 수 없게 바꾼 값
                </td>
                <td>서비스하지 않는 지역의 접속 제한, 하루 이용 한도 적용, 한도를 피하려는 이용과 이용 정지를 피하려는 가입 방지</td>
                <td>제15조제1항제6호 (정당한 이익)</td>
              </tr>
              <tr>
                <th scope="row">서버 오류</th>
                <td>IP 주소, 접속한 주소, 브라우저 정보, 오류 내용</td>
                <td>장애와 보안 문제 확인</td>
                <td>제15조제1항제6호 (정당한 이익)</td>
              </tr>
              <tr>
                <th scope="row">공개된 공시 검증</th>
                <td>공시 서류에 적힌 임원 등의 이름과 직위</td>
                <td>공시 내용의 검증과 근거 표시</td>
                <td>제15조제1항제6호 (정당한 이익)</td>
              </tr>
              <tr>
                <th scope="row">문의</th>
                <td>문의한 사람의 이메일 주소와 문의 내용</td>
                <td>답변과 분쟁 처리</td>
                <td>제15조제1항제4호·제6호</td>
              </tr>
            </tbody>
          </table>
        </div>
        <h3>동의를 받아 처리하는 개인정보</h3>
        <div className="legal-table">
          <table>
            <thead>
              <tr>
                <th scope="col">언제</th>
                <th scope="col">항목</th>
                <th scope="col">목적</th>
                <th scope="col">동의하지 않으면</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th scope="row">공시 전 파일의 AI 분석</th>
                <td>
                  파일에서 뽑은 항목 이름, 표의 줄과 열 이름, 구역 이름, 주석 제목, 표 바로 앞의 설명 일부(120자까지), 일부 표의 금액, 그 안에 적힌 회사나
                  사람의 이름과 사건 설명
                </td>
                <td>AI로 계정과목 연결과 원인 추정 (Google로 전송)</td>
                <td>AI 분석을 할 수 없습니다. 코드 검증은 그대로 이용할 수 있습니다.</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p>주민등록번호 등 고유식별정보와 건강정보 등 민감정보는 요구하지 않습니다. 이런 정보가 든 파일은 올리지 마세요.</p>
        <h2>2. 개인정보를 받는 곳</h2>
        <ul>
          <li>
            <b>로그인 서비스:</b> 네이버, 카카오, Google 중 회원이 고른 곳에서 이용자 식별자를 받습니다.
          </li>
          <li>
            <b>공개된 공시:</b> 금융감독원 OpenDART 등에서 공시 서류를 받습니다. 서류에 적힌 분이 요구하면 수집 출처와 처리 목적, 처리 정지를 요구할 권리가
            있다는 사실을 바로 알려 드립니다.
          </li>
          <li>
            <b>이용자:</b> 올린 파일과 문의 내용은 이용자에게서 직접 받습니다.
          </li>
        </ul>
        <h2>3. 보유 기간과 파기</h2>
        <div className="legal-table">
          <table>
            <thead>
              <tr>
                <th scope="col">정보</th>
                <th scope="col">보유 기간</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th scope="row">로그인 식별자, 연결 해제용 토큰, 동의 기록, 검증 목록, 로그인하고 요청한 기록</th>
                <td>계정을 삭제할 때까지</td>
              </tr>
              <tr>
                <th scope="row">로그인하지 않고 요청한 기록</th>
                <td>7일</td>
              </tr>
              <tr>
                <th scope="row">세션 정보</th>
                <td>로그아웃할 때까지. 이용하지 않으면 마지막으로 이용한 날부터 14일</td>
              </tr>
              <tr>
                <th scope="row">한도나 이용 정지를 피하는 이용을 막으려고 바꾼 계정 식별자</th>
                <td>그날까지 (다음 날 0시 5분쯤 삭제). 이용이 정지된 계정이면 정지가 끝날 때까지</td>
              </tr>
              <tr>
                <th scope="row">IP 주소를 알아볼 수 없게 바꾼 값</th>
                <td>그날까지 (서버 메모리에만 보관)</td>
              </tr>
              <tr>
                <th scope="row">공시 전 파일과 코드 검증 결과</th>
                <td>검증이 끝나면 바로 삭제</td>
              </tr>
              <tr>
                <th scope="row">공시 전 파일의 AI 분석에 쓰는 질문과 답, 파일 확인 값</th>
                <td>
                  결과를 받거나, 분석을 그만두거나, 로그아웃하거나, 계정을 삭제하면 바로 삭제. 결과를 받지 않으면 분석이 끝나거나 멈춘 지 1시간 뒤, 끝나지
                  않아도 시작한 지 24시간 뒤 삭제 (서버 메모리에만 보관)
                </td>
              </tr>
              <tr>
                <th scope="row">서버 오류 기록</th>
                <td>30일 이내</td>
              </tr>
              <tr>
                <th scope="row">데이터베이스 백업</th>
                <td>만든 날부터 14일. 자동 삭제가 하루쯤 늦어질 수 있습니다.</td>
              </tr>
              <tr>
                <th scope="row">문의 내용</th>
                <td>답변이 끝난 날부터 1년</td>
              </tr>
              <tr>
                <th scope="row">공개된 공시의 검증 결과</th>
                <td>서비스를 운영하는 동안. 누가 요청했는지는 적지 않습니다. 내려받은 공시 파일은 7일, AI의 답은 30일 보관합니다.</td>
              </tr>
            </tbody>
          </table>
        </div>
        <ul>
          <li>보유 기간이 끝나거나 목적을 이루면 바로 파기합니다. 전자 파일은 복구하기 어려운 방법으로 삭제합니다.</li>
          <li>
            삭제한 계정의 정보는 백업에 최대 14일쯤 남아 있다가 백업과 함께 삭제됩니다. 그동안에는 서비스 복구에만 씁니다. 백업으로 복구할 때는 삭제한 계정의
            정보를 다시 삭제합니다. 다만 서버의 데이터베이스를 모두 잃으면 마지막 백업 뒤에 삭제한 계정의 정보가 되살아날 수 있습니다. 이 경우 서비스 화면에
            알리며, 계정 화면에서 다시 삭제할 수 있습니다.
          </li>
          <li>다른 법령에 따라 더 보관해야 하는 정보가 생기면 항목과 근거를 이 방침에 적고 따로 보관합니다.</li>
        </ul>
        <h2>4. 다른 회사에 제공하는 개인정보</h2>
        <p>운영자는 아래 경우와 법에서 정한 경우를 빼고는 개인정보를 다른 곳에 제공하지 않습니다.</p>
        <div className="legal-table">
          <table>
            <thead>
              <tr>
                <th scope="col">받는 곳</th>
                <th scope="col">목적</th>
                <th scope="col">항목</th>
                <th scope="col">보유 기간</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th scope="row">Google LLC</th>
                <td>AI 분석 결과 제공, Google의 제품과 기술 개선, 부정 이용 확인</td>
                <td>1번의 “동의를 받아 처리하는 개인정보”에 적은 항목</td>
                <td>Google의 약관과 정책에 따름. Google은 무료 API로 받은 내용의 보유 기간을 약관에 밝히지 않았습니다.</td>
              </tr>
            </tbody>
          </table>
        </div>
        <ul>
          <li>
            공개된 공시를 AI로 분석할 때도 항목 이름, 표의 줄과 열 이름, 주석 제목, 표 바로 앞의 설명 일부, 일부 금액을 같은 방법으로 보냅니다. 그 안에 공시에
            적힌 이름이 들어 있을 수 있습니다.
          </li>
          <li>이용자의 로그인 식별자, IP 주소, 올린 파일 자체는 Google의 AI 서비스로 보내지 않습니다.</li>
          <li>계정을 삭제할 때는 연결을 끊으려고 회원이 쓴 로그인 서비스에 연결 해제를 요청합니다.</li>
        </ul>
        <h2>5. 맡겨서 처리하는 개인정보</h2>
        <div className="legal-table">
          <table>
            <thead>
              <tr>
                <th scope="col">맡은 곳</th>
                <th scope="col">맡긴 일</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th scope="row">Amazon Web Services Korea LLC</th>
                <td>서버와 백업 저장 공간 제공</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p>
          문의는 Google의 Gmail로 받으므로 문의한 분의 이메일 주소와 문의 내용은 Google의 서버에 저장됩니다. 맡은 곳이나 맡긴 일이 바뀌면 이 방침을 고쳐
          알립니다.
        </p>
        <h2>6. 국외로 보내는 개인정보</h2>
        <div className="legal-table">
          <table>
            <thead>
              <tr>
                <th scope="col">구분</th>
                <th scope="col">서버와 백업</th>
                <th scope="col">공시 전 파일의 AI 분석</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th scope="row">근거</th>
                <td>개인정보 보호법 제28조의8제1항제3호 가목 (계약 이행에 필요한 위탁과 보관)</td>
                <td>제28조의8제1항제1호 (별도 동의)</td>
              </tr>
              <tr>
                <th scope="row">받는 곳과 연락처</th>
                <td>Amazon Web Services Korea LLC, aws-korea-privacy@amazon.com</td>
                <td>Google LLC, 국내대리인 구글코리아 유한회사 02-722-7778, data-access-requests@google.com</td>
              </tr>
              <tr>
                <th scope="row">나라</th>
                <td>호주 (시드니)</td>
                <td>미국 등 Google이 시설을 운영하는 나라</td>
              </tr>
              <tr>
                <th scope="row">시기와 방법</th>
                <td>서비스를 이용할 때마다 암호화된 통신으로 전송. 백업은 매일 한 번과 서비스를 새로 배포하거나 복구하기 직전</td>
                <td>동의하고 AI 분석을 시작할 때 암호화된 통신으로 전송</td>
              </tr>
              <tr>
                <th scope="row">항목</th>
                <td>1번에 적은 정보 (문의 내용은 제외)</td>
                <td>1번의 “동의를 받아 처리하는 개인정보”에 적은 항목</td>
              </tr>
              <tr>
                <th scope="row">목적</th>
                <td>서버 운영과 백업 보관</td>
                <td>AI 분석 결과 제공, Google의 제품과 기술 개선, 부정 이용 확인</td>
              </tr>
              <tr>
                <th scope="row">보유 기간</th>
                <td>3번에 적은 기간</td>
                <td>Google의 약관과 정책에 따름 (약관에 기간을 밝히지 않음)</td>
              </tr>
              <tr>
                <th scope="row">거부하는 방법과 효과</th>
                <td>서비스를 이용하지 않거나 계정을 삭제하면 됩니다. 이 경우 서비스를 이용할 수 없습니다.</td>
                <td>동의하지 않으면 됩니다. AI 분석만 할 수 없고, 코드 검증은 이용할 수 있습니다.</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p>분석 중에 그만두면 이미 보내고 있던 질문을 빼고는 더 보내지 않습니다. 이미 Google로 보낸 내용은 운영자가 되돌리거나 지울 수 없습니다.</p>
        <h2>7. AI와 개인정보</h2>
        <ul>
          <li>
            <b>운영자의 학습:</b> 올린 파일, 질문과 답, 검증 결과를 자체 AI 모델의 학습에 쓰지 않습니다.
          </li>
          <li>
            <b>Google의 이용:</b> 지금 쓰는 무료 Gemini API로 보낸 내용은 Google이 제품과 기계학습 기술을 개선하는 데 쓸 수 있고, 사람이 읽을 수 있습니다.
          </li>
          <li>
            <b>거부:</b> AI 분석을 누르지 않으면 분석을 위해 새로 보내는 내용이 없습니다. 이미 다른 이용자가 분석한 공개 공시에는 저장된 AI 결과가 보일 수
            있습니다.
          </li>
          <li>
            <b>신고:</b> AI 결과에 잘못된 내용이나 개인정보가 보이면 10번의 연락처로 알려 주세요. 확인해서 고치거나 지웁니다.
          </li>
        </ul>
        <h2>8. 쿠키</h2>
        <div className="legal-table">
          <table>
            <thead>
              <tr>
                <th scope="col">이름</th>
                <th scope="col">쓰임</th>
                <th scope="col">기간</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th scope="row">tieout</th>
                <td>로그인 유지</td>
                <td>14일</td>
              </tr>
              <tr>
                <th scope="row">tieout_visitor</th>
                <td>로그인하지 않은 이용자의 하루 이용 횟수 확인</td>
                <td>1일</td>
              </tr>
              <tr>
                <th scope="row">보안 확인용 쿠키</th>
                <td>다른 사이트가 이용자인 것처럼 요청하는 일을 막음</td>
                <td>브라우저를 닫을 때까지</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p>
          브라우저 설정에서 쿠키를 지우거나 막을 수 있습니다. 막으면 로그인과 검증을 이용하지 못할 수 있습니다. 광고나 방문 분석을 위한 쿠키는 쓰지 않습니다.
        </p>
        <h2>9. 이용자의 권리</h2>
        <ul>
          <li>이용자는 언제든지 자기 개인정보의 열람, 정정, 삭제, 처리 정지를 요구하고 동의를 철회할 수 있습니다.</li>
          <li>
            <b>회원:</b> 계정 화면에서 연결된 로그인과 이용 정보를 보고 계정을 직접 삭제할 수 있습니다. 그 밖의 요구는 10번의 연락처로 보내 주세요. 이름과
            이메일을 보관하지 않으므로, 로그인한 상태를 확인하는 방법으로 본인인지 확인합니다.
          </li>
          <li>
            <b>공시에 이름이 적힌 분:</b> 접수번호와 해당 부분을 적어 10번의 연락처로 요구할 수 있습니다. 공시 원문의 수정이나 삭제는 공시를 제출한 회사에
            요청해야 합니다.
          </li>
          <li>열람 요구에는 10일 안에 답합니다. 법에 따라 요구를 들어줄 수 없으면 이유와 이의를 제기하는 방법을 알립니다.</li>
          <li>대리인을 통해 요구할 때는 위임받았다는 사실을 확인할 수 있는 서류를 내야 합니다.</li>
          <li>서비스는 만 18세 이상만 이용할 수 있으며, 만 14세 미만 아동의 개인정보를 일부러 수집하지 않습니다. 수집한 사실을 알게 되면 바로 삭제합니다.</li>
        </ul>
        <h2>10. 개인정보 보호책임자</h2>
        <ul>
          <li>이름: {OPERATOR}</li>
          <li>
            이메일: <a href={`mailto:${EMAIL}`}>{EMAIL}</a>
          </li>
          {PHONE && <li>전화: {PHONE}</li>}
        </ul>
        <h2>11. 안전하게 지키는 방법</h2>
        <ul>
          <li>이용자와 서버 사이의 통신, 서버의 저장 장치, 백업을 암호화합니다.</li>
          <li>연결 해제용 토큰은 데이터베이스 안에서 한 번 더 암호화합니다.</li>
          <li>서버와 백업에 접근할 수 있는 사람을 운영자로 제한합니다.</li>
          <li>공시 전 파일은 외부 인터넷에 연결할 수 없는 별도 프로그램에서 읽습니다.</li>
          <li>공시 전 파일의 내용을 로그와 백업에 남기지 않습니다.</li>
        </ul>
        <h2>12. 개인정보가 유출되면</h2>
        <p>
          유출된 사실을 알게 되면 72시간 안에 유출된 항목과 시점, 피해를 줄이는 방법, 대응 조치, 문의처를 알립니다. 회원의 연락처를 받지 않으므로 서비스 화면에
          30일 이상 게시합니다. 법에서 정한 경우에는 개인정보보호위원회나 한국인터넷진흥원에도 신고합니다.
        </p>
        <h2>13. 도움을 받을 수 있는 곳</h2>
        <div className="legal-table">
          <table>
            <thead>
              <tr>
                <th scope="col">기관</th>
                <th scope="col">전화</th>
                <th scope="col">홈페이지</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th scope="row">개인정보 분쟁조정위원회</th>
                <td>1833-6972</td>
                <td>www.kopico.go.kr</td>
              </tr>
              <tr>
                <th scope="row">개인정보 침해신고센터</th>
                <td>118</td>
                <td>privacy.kisa.or.kr</td>
              </tr>
              <tr>
                <th scope="row">경찰청 사이버범죄 신고시스템</th>
                <td>182</td>
                <td>ecrm.police.go.kr</td>
              </tr>
            </tbody>
          </table>
        </div>
        <h2>14. 방침의 변경</h2>
        <p>
          이 방침을 바꾸면 바뀌는 내용과 시행일을 시행 7일 전부터 서비스 화면에 알립니다. 이용자의 권리에 중요한 변경은 30일 전부터 알리고, 이전 방침도 볼 수
          있게 합니다. 동의가 필요한 변경은 다시 동의를 받습니다.
        </p>
        <p>이 방침은 {EFFECTIVE}부터 시행합니다.</p>
      </div>
    </main>
  );
}
