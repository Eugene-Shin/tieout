# AWS에 배포하고 관리하기

서비스를 AWS 서버 한 대에 띄운다. 자원은 테라폼(`infra/aws`)이, 서비스는 `infra/server`의 스크립트가 맡고, 모두 GitHub Actions의 `deploy` 워크플로에서 손으로 돌린다. 컨테이너 구성은 [서비스 띄우기](service.md)에 있다.

사이트는 누구나 연다. 외부 AI 연결(MCP)도 열려 있고, 이용자가 로그인해 허락해야 계정에 연결된다.

| 무엇 | 어디 |
|---|---|
| 서버 | EC2 c7i-flex.large(x86, vCPU 2개, 메모리 4GB), Ubuntu 24.04, 시드니. 무료 플랜에서 만들 수 있는 4GB 서버다 |
| 이미지 | ECR `tieout/api`, `tieout/web`, `tieout/worker`. 태그는 커밋 해시. 최근 5개 |
| 백업 | S3 `tieout-data-계정번호/backups/`. 매일 02:30(한국 시각)과 배포 직전. 14일 뒤 삭제 |
| 비밀 값 | SSM Parameter Store `/tieout/secret/`. 암호화. 테라폼 상태와 GitHub에는 남지 않는다. 다만 main의 워크플로는 서버에서 관리자 권한으로 스크립트를 돌리므로, main에 병합할 수 있는 사람은 읽을 수 있는 셈이다 |
| 테라폼 상태 | S3 `tieout-state-계정번호`. 비공개, 암호화, 지난 판 90일 보관 |

비용(2026-12-29 가격표, 세금 별도): 서버 시간당 0.11072달러, 디스크 40GB 월 3.84달러, 고정 IP 월 3.65달러. 계속 켜면 월 약 88달러.

## 처음 한 번

1. CloudFormation(시드니)에서 `infra/aws/bootstrap.yaml`로 `tieout-bootstrap` 스택을 만든다. 상태 버킷, GitHub 로그인 권한, 비용 알림이 생긴다.
2. CloudShell에 `infra/aws/secrets.sh`를 올려 `bash secrets.sh`로 비밀 값을 넣는다.
3. 저장소 비밀 값(Settings → Secrets and variables → Actions → Secrets) `AWS_ROLE_ARN`에 스택 출력의 `DeployRoleArn`을 넣는다. 변수(Variables)에 넣어도 돌지만, 계정 번호가 실행 기록에 남는다.
4. `deploy` 워크플로를 `plan`으로 돌려 만들 것을 확인하고, `apply`로 만든다. 끝에 주소가 나온다.
5. `release`로 서비스를 띄운다. 새 서버는 설치가 끝날 때까지 몇 분 걸린다.

## 평소

| 할 일 | 방법 |
|---|---|
| 새 버전 올리기 | main에 병합한 뒤 `release`. 백업하고, 새 버전이 뜨지 않으면 앞 버전으로 스스로 돌아간다 |
| 앞 버전으로 되돌리기 | `release`에 `version`으로 앞 커밋 해시 |
| 켜고 끄기 | `stop`, `start`. 평소에는 계속 켜 둔다 |
| 다시 잠그기 | 급하면 `stop`. 비밀번호를 아는 사람만 들어오게 하려면 `infra/server`에서 사이트 비밀번호를 뺀 커밋을 되돌려(`git revert`) 병합하고 `release`. 비밀번호는 Parameter Store의 `TIEOUT_SITE_PASSWORD`를 다시 쓴다 |
| 설정 바꾸기 | `infra/server/service.env`를 고쳐 올린다 |
| 비밀 값 바꾸기 | `secrets.sh`를 다시 돌리고 `release`. DB 비밀번호 세 개와 `TIEOUT_TOKEN_KEY`는 바꾸지 않는다 |
| 도메인 붙이기 | 저장소 변수 `TIEOUT_DOMAIN`을 넣고 `apply`. 나온 IP로 도메인과 `www`의 A 레코드를 만든 뒤 `release`. `www`는 도메인으로 넘긴다 |
| 서버에 들어가기 | 콘솔의 Session Manager. SSH는 열지 않았다 |

버전을 되돌려도 DB 구조는 되돌아가지 않는다. 옛 버전이 새 구조에서 돌지 않으면 배포 직전 백업으로 DB도 되돌린다.

### 운영 화면 열기

운영 화면(`/admin`)은 서버에서 지정한 계정만 쓴다. 이메일이나 로그인 서비스로는 권한을 주지 않는다. 지정하지 않은 계정에는 주소가 없는 것처럼 답한다.

1. `secrets.sh`를 돌려 운영 화면 인증 열쇠를 만들고, 휴대폰의 인증 앱(Google Authenticator 등)에 넣은 뒤 `release`한다.
2. 사이트에 로그인해 계정 화면에서 계정 번호(여덟 자리)를 확인한다.
3. Session Manager로 들어가 `sudo -i` 뒤에 돌린다.

```bash
cd /opt/tieout/current
sh infra/server/operator.sh grant 계정번호    # 지정. 푸는 것은 revoke, 지금 목록은 list
```

계정 화면에 "운영 화면" 단추가 생긴다. 들어갈 때 인증 앱의 번호를 넣으면 그 브라우저에서는 7일 동안 다시 묻지 않는다. 로그아웃하면 다시 묻고, `revoke`는 바로 막는다. 인증 열쇠를 잃어버리면 1번을 다시 하고, 이미 열린 브라우저도 막게 `revoke`와 `grant`를 차례로 돌린다.

### 심사용 로그인 켜고 끄기

커넥터 목록의 심사자는 소셜 로그인을 쓸 수 없어 비밀번호로 들어온다. 심사할 때만 켠다. 꺼져 있으면 `/login/review`와 `/api/review`는 없는 주소처럼 보인다.

1. `secrets.sh`에서 심사용 로그인을 `on`으로 하면 무작위 비밀번호가 한 번 보인다. 심사 신청서에만 넣고 `release`한다.
2. 심사자는 `/login/review`에서 들어온 뒤 같은 브라우저에서 커넥터를 연결한다.
3. 심사가 끝나면 `secrets.sh`에서 `off`로 하고 `release`한다. 열려 있던 브라우저와 연결한 앱도 끊는다. 비밀번호를 바꿀 때도 끄고 `release`한 뒤 다시 켠다.

이 기능의 코드를 되돌릴 때는 먼저 끄고 `release`한 뒤 `/api/review`가 404인지 확인한다. 켜 둔 채로 되돌리면 심사자의 브라우저와 앱을 끊는 코드가 함께 사라진다.

심사용 계정은 보통 계정과 권한과 한도가 같다. 운영자로 지정하지 않는다. 삭제하거나 다른 로그인을 연결할 수 없다.

### 모델 바꾸기

`service.env`의 `TIEOUT_MODEL`(이름은 `worker/harness/models.yaml`)과 한도 값을 바꾸고, `secrets.sh`로 `TIEOUT_MODEL_KEY`를 바꾼 뒤 `release`한다. 코드는 고치지 않는다. AI 분석만 끄려면 운영 화면의 설정에서 끈다. 배포로도 끄려면 `TIEOUT_MODEL_MONTHLY_USD=0`으로 두고 `release`한다.

## 백업과 복구

Session Manager로 들어가 `sudo -i` 뒤에 돌린다.

```bash
aws s3 ls s3://tieout-data-계정번호/backups/
sh /opt/tieout/current/infra/server/backup.sh                      # 지금 백업
sh /opt/tieout/current/infra/server/restore.sh backups/이름.dump   # 되돌리기. 지금 DB는 먼저 백업한다
```

- 되돌릴 때 지금 DB에 없는 계정과 로그인 연결은 백업에서도 지운다. 그사이에 탈퇴한 계정이 되살아나지 않게 하기 위해서다. 로그인과 앱 연결은 모두 풀린다.
- 이용 정지와 화면 알림도 백업한 때로 돌아간다. 그 뒤에 넣은 것은 `before-restore` 백업에서 찾아 다시 넣는다([서비스 띄우기](service.md)).
- 새 서버이거나 계정이 잘못 지워져 되돌리는 것이면 뒤에 `all`을 붙인다. 이때는 백업한 뒤에 탈퇴한 계정이 되살아난다. 옛 서버의 DB가 남아 있으면 api를 멈춘 뒤 새로 백업해 그것으로 되돌린다. 남아 있지 않으면 누가 탈퇴했는지 알 수 없다(백업은 매일이라 많아도 하루치).

- 백업에는 계정 식별자와 검증 결과가 있다. 탈퇴한 계정도 백업에는 14일까지 남는다.
- 올린 공시 전 파일은 백업에 없다. 메모리에서만 다루고, 그 메모리가 디스크로 옮겨지지 않게 `proxy`, `api`, `reader`, `worker`는 스왑과 메모리 덤프를 쓰지 않는다. AI 분석에 쓰는 질문과 답은 `worker`의 메모리에만 있어, `release`나 재부팅을 하면 분석 중이던 공시 전 파일은 이용자가 처음부터 다시 해야 한다.

## 서버 기록

컨테이너의 기록은 서버의 journald에 있고 30일 안에 지워진다. 1GB를 넘으면 더 일찍 지워진다. 요청마다 남기는 접속 기록은 없지만 오류 기록에는 IP가 있을 수 있다.

```bash
journalctl CONTAINER_NAME=tieout-api-1 --since "2 days ago"
```

배포가 실패하면 마지막 몇 줄이 GitHub Actions에도 남는다. IP는 지우고 보낸다.

## 장애 알림

GitHub Actions의 watch가 15분마다 화면 서버(`/robots.txt`)와 `/api/status`를 본다. 네 번 이어서 열리지 않거나, 검증이 10분 넘게 멈췄거나, 한 시간 동안 우리 쪽 문제로 절반 이상(5건부터) 실패하면 작업이 실패로 끝나고 GitHub가 저장소 소유자에게 메일을 보낸다. 고쳐질 때까지 두 시간에 한 번만 다시 보낸다.

- 메일을 받으려면 GitHub의 [알림 설정](https://github.com/settings/notifications)에서 Actions의 메일을 켜 둔다.
- GitHub가 붐비면 몇 분에서 몇십 분 늦게 돌 수 있다.
- 공개 저장소에 60일 동안 활동이 없으면 GitHub가 예약 실행을 끈다. Actions 화면의 watch에서 다시 켠다.
- 서버를 일부러 멈출 때(`stop`)는 같은 화면에서 watch를 꺼 둔다.

## 접속을 막는 지역

[Gemini API 약관](https://ai.google.dev/gemini-api/terms)은 유럽경제지역·스위스·영국의 이용자에게 유료 서비스만 제공하게 한다. 그래서 이 지역의 IP에는 451로 답한다. 목록은 [ip-location-db](https://github.com/sapics/ip-location-db)의 `user-country`(PDDL)이고, 배포할 때와 매주 월요일 03:10(한국 시각)에 `infra/server/blocked.sh`가 새로 받는다. 받지 못하면 있던 목록을 쓴다.

- IP로 짐작하는 것이라 VPN을 쓰는 이용자는 막지 못하고, 다른 나라의 IP를 잘못 막을 수도 있다.
- 직접 띄운 모델로 바꾸면 Caddyfile의 `@blocked` 줄을 뺄 수 있다.

## 저장소를 공개로 바꾸기 전에

- 옛 `deploy` 실행 기록을 지운다. 공개하면 지난 실행 기록까지 누구나 본다. 공개한 뒤의 `release`는 서버의 오류 출력을 싣지 않으므로, 실패하면 Session Manager로 들어가 `journalctl`로 본다.
- Settings → Actions → General에서 "Require approval for all external contributors"를 고른다. 포크의 PR은 비밀 값과 AWS 로그인을 받지 못하지만, 남이 고친 코드가 묻지 않고 돌지 않게 한다.
- main에 강제 푸시와 삭제를 막는 규칙을 둔다. AWS에는 main의 워크플로만 들어갈 수 있다.
- Settings에서 secret scanning과 push protection을 켠다.

## 크레딧이 끝나기 전에

무료 플랜은 크레딧이 바닥나거나 가입 6개월이 되면 계정과 서버가 멈춘다. 크레딧이 50%, 25%, 10% 남으면 메일이 온다. 받은 크레딧 금액은 스택의 `CreditsUsd`에 적는다.

25% 메일을 받으면 옮길 곳을 준비하고 백업을 밖으로 옮긴다.

1. 서버에서 `backup.sh`를 돌린다.
2. CloudShell에서 `aws s3 cp s3://tieout-data-계정번호/backups/이름.dump .` 뒤에 "작업 → 파일 다운로드"로 받는다.
3. Parameter Store에서 `TIEOUT_TOKEN_KEY`를 비밀번호 관리자에 옮긴다. 이 키가 없으면 저장된 로그인 갱신 토큰을 읽지 못한다.
4. 백업 파일은 암호를 걸어 보관한다.

### GCP로 옮기기

AWS에 묶인 것은 `infra/aws`와, 스크립트에서 `aws`를 부르는 세 곳(설정 읽기, 이미지 로그인, 백업 올리기)이다. 컨테이너, `service.env`, Caddyfile은 그대로 쓴다.

1. `infra/gcp`에 같은 것을 만든다: Compute Engine(x86, 메모리 4GB 이상), Artifact Registry, Cloud Storage, Secret Manager, GitHub용 Workload Identity.
2. 위 세 곳을 `gcloud` 명령으로 바꾼다.
3. 새 서버에 띄운다. 옛 서버의 api를 멈추고 백업해, 그 백업으로 새 서버에서 `restore.sh`를 `all`과 함께 돌린다.
4. 도메인의 A 레코드를 새 IP로 바꾼다. 도메인을 그대로 쓰면 로그인 앱 설정은 바꾸지 않아도 된다.
5. `service.env`의 `TIEOUT_SERVER_LOCATION`을 고치고, 며칠 본 뒤 AWS를 지운다.

## 전체 삭제

되돌릴 수 없다. 먼저 백업을 받아 둔다.

1. `destroy`를 고르고 `confirm`에 `tieout`을 적어 돌린다. 서버, IP, 이미지, 백업이 지워진다.
2. Parameter Store에서 `/tieout/secret/` 값을 지운다.
3. CloudFormation에서 `tieout-bootstrap` 스택을 지운다.
4. S3에서 `tieout-state-계정번호`를 비우고 지운다. 실수로 지우지 않게 스택이 남겨 둔다.
5. 저장소 비밀 값 `AWS_ROLE_ARN`과 Gemini, 로그인 앱의 키를 지운다.

## 공개한 뒤에

- 검색에 빨리 나오게 하려면 Google Search Console과 네이버 서치어드바이저에 `/sitemap.xml`을 알린다. 결과, 목록, 계정, 운영 화면은 화면마다 noindex로 빠진다.
- 외부 AI 연결을 급히 닫으려면 `service.env`의 `TIEOUT_APPS`를 `false`로 바꿔 배포한다. `/mcp`와 연결에 쓰는 주소가 모두 404로 답하고, 이미 연결된 서비스도 쓰지 못한다. 이용자는 계정 화면에서 연결을 해제할 수 있다.
- 배포한 서버에서 [부하 시험](load-test.md)의 `usual`, `rush`를 돌려 크기를 다시 정한다.
