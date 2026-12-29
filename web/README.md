# web

Next.js 화면. 검증 요청과 결과는 백엔드 API(`api/`)에서 받고, 금액은 계산하지 않고 받은 대로 보여 준다.

```bash
pnpm install
TIEOUT_API_URL=http://localhost:8080 pnpm dev   # http://localhost:3000
make -C .. check-web                            # 린트, 타입, 테스트, 빌드, 브라우저 테스트
```

- 브라우저 테스트는 API를 가로채므로 백엔드 없이 돈다. 처음 한 번 `pnpm playwright install chromium`이 필요하다. 이미 있는 Chromium을 쓰려면 `CHROMIUM_PATH`에 경로를 넣는다.
- 배포할 때는 앞의 프록시가 `/api`, `/oauth2`, `/login/oauth2`를 백엔드로 보낸다. 쿠키를 함께 쓰므로 두 서버는 같은 주소에 있어야 한다.
- 스크립트는 요청마다 새로 만드는 nonce가 있어야 실행된다(`src/proxy.ts`).
- 첫 화면의 예시 회사 으라차차전자는 가상 회사다. 결과는 `src/lib/sample.json`에 있다.
- 공시 전 파일과 그 결과는 브라우저 메모리에만 둔다. 새로 고치면 사라진다. AI 분석은 동의를 받은 뒤 파일을 다시 보내서 한다(`src/lib/useFileAnalysis.ts`).
