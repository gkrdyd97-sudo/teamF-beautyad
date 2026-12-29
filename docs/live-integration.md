# C 실제 통합 진입점 — feat/live-workflow-integration

기준 dev bbb3f18(A PR #6, B PR #7, C UTF-8 수정 포함).
A/B 서비스·공통 Schema·기존 Mock은 수정하지 않는다. 같은 Workflow/StateGraph/업무 DB/checkpointer를 쓴다.
이 문서는 실행 준비 방법이며 실서비스 성공 증거가 아니다. 이 브랜치 작업에서는 실제 외부 호출을 하지 않았다.

## 실행 경로

- 기존 `python -m app.api` / Docker Compose: 그대로 Mock(8000).
- 새 `python -m app.api.integration`: 명시적인 실제 통합(127.0.0.1:8020, 단일 worker).
- A의 8010 서버는 A 단독 시험용이다. 그 서버의 작업을 8020으로 이전하지 않는다.
- A 화면으로 같은 상품 시트를 작성하고, 전체 승인은 C 화면을 8020에 연결해 진행한다.
- `WithModel(BeautyCollection())` → `BeautyCreative()` → `HiggsfieldVideo()`를 주입한다.
  고정 모델을 HITL2 후보에 넣고, 사람의 선택 목록에 model:teamf가 없으면 서버가 거절한다.
- 외부 게시 기본값은 DisabledPublication이다. Mock 성공으로 표시하지 않으며 HITL4 게시 승인을 차단한다.
- LIVE_PUBLICATION=enabled일 때만 실제 ExternalPublication을 주입한다. ENABLE_EXTERNAL_WRITES와 목적지·토큰이 별도로 필요하다.

## 현재 가능한 범위와 남은 중단점

1. 실제 로컬 랭킹/상품 시트 읽기 → HITL1/2 → 실제 대본 → HITL3 → 실제 영상 생성 경로를 조립했다.
2. 실제 서비스 검증은 **미실행**이다. 입력 준비·비용·사용권·인증은 사람이 확인해야 한다.
3. B 거래 내역은 작업 ID가 아닌 계정의 시간 구간으로 묶는다. 따라서 이 factory는
   `usage_basis="unverified"`를 고정한다. 환경변수만으로 provider_verified를 붙이지 않는다.
4. 정상적으로 영상이 생성되어도 비용 확인이 불충분하면 기존 그래프가
   `MANUAL_REQUIRED(credit_usage_unverified/missing_credit_usage)`에서 멈춘다.
   그 영상은 검토자 전용 cost-pending/video에서 경로·MP4·hash·operation/version을 검증한 뒤 재생할 수 있다.
   재생은 비용 확인, HITL4 승인, 게시 허가를 의미하지 않는다. 승인 우회 API도 추가하지 않았다.
5. 그러므로 이 진입점만으로 실제 Drive/Sheets/Slack까지 자동 완료되는 것은 아니다.
   작업별 비용 확인 증거와 안전한 확인 후 재개 계약은 B/C 합의 및 후속 구현이 필요하다.
6. 기본은 **영상+자막만**. `LIVE_AUDIO=enabled`면 내레이션(Hana, Seed Audio 1.5), `LIVE_MUSIC=enabled`면 배경음악.
   제작 조건과 비용 내역이 대본(마지막 컷 설명)에 들어가 HITL3에서 함께 승인되며, 승인 조건과 다르면 생성 전에 멈춘다(20초 내레이션만: 예상 52, 팀 합의 전체 한도 55).
   이하 원래 설명: B의 기본 내레이션·음악 기능을 삭제한 것이 아니다.
   부가 생성 비용을 대본 승인에 결합하는 계약 전에는 자동 호출하지 않는다.

## 준비

```bash
cd /Users/hakyongjung/Documents/teamF-beautyad
uv sync --locked --group ui --group video
# OAuth를 사용할 때만: uv run --locked --with keyring python -m app.video.oauth login
```

`.env`를 기존 설정을 덮어쓰지 않고 편집한다. 키·쿠키·실제 자료는 Git/채팅에 넣지 않는다.
다음 값은 실제 권한/예산/사용권을 확인한 **사람이** 설정한다. 값 자체가 증빙은 아니다.

```dotenv
ENABLE_LIVE_WORKFLOW=approved-test-only
LIVE_INPUT_RIGHTS=confirmed-for-ai-test
LIVE_ACCOUNT_EXCLUSIVE=confirmed
LIVE_PUBLICATION=disabled
LIVE_WORKFLOW_DB=artifacts/live/workflow.db
LIVE_CHECKPOINT_DB=artifacts/live/checkpoints.db
VIDEO_ARTIFACT_ROOT=artifacts/video
TEAMF_COLLECTION_DIR=data/collection/oliveyoung
TEAMF_COMPARISON_DIR=data/comparisons
```

LOCAL_TRIGGER_TOKEN/LOCAL_APPROVER_TOKEN은 서로 다른 새 값, LOCAL_APPROVER_ID는 실제 검토자 식별자로 설정한다.
OPENAI_API_KEY, TEAMF_MODEL_URL, Higgsfield 인증이 필요하다. OAuth 계정 로그인은 실행하는 PC에서 한다.
keyring은 자동으로 발급/로그인하지 않으며 설정 점검도 토큰 접근 권한까지 검증하지 않는다.

IMAGEIO_FFMPEG_EXE와 TEAMF_KOREAN_FONT에는 설치된 실행 파일·라이선스가 확인된 폰트 경로를 지정한다.
빈 값은 제거하거나 실제 경로로 바꾼다. 현재 Dockerfile은 실제 영상용 이미지가 아니다.

A가 준비할 것:
- 24시간 이내 ranking.csv(브라우저로 저장한 자료를 가져오는 현재 방식; 무인 수집 아님).
- 선택 상품 product.json, 근거, 권리가 확인된 제품 사진/packshot, 필요 시 비교 원본.
- `model:teamf`의 승인된 업로드 URL과 원본 모델 파일. 실제 광고/외부 AI 업로드 권한을 따로 확인.
- A 문서의 '시험용' 표시는 외부 AI 서비스로 업로드할 권한을 자동으로 부여하지 않는다.

## 네트워크 없는 설정 점검

```bash
uv run --locked --env-file .env --group video python -m app.api.integration --check
```

키 값·토큰은 출력하지 않는다. 웹 접근, AI 호출, 영상 생성, 외부 쓰기는 하지 않는다.
기존 자료·의존성·설정만 검사하며 계정 실제 접근/상품 시트 전체/사용권/크레딧 잔액은 보증하지 않는다.

## 서버와 화면(실제 실행 전 별도 승인)

```bash
# 터미널 1. 생성 중 --reload/다중 workers/다른 계정 작업 실행 금지.
uv run --locked --env-file .env --group video --with keyring python -m app.api.integration

# 터미널 2. 이 터미널의 API_BASE_URL은 반드시 실제 서버를 가리킨다.
API_BASE_URL=http://127.0.0.1:8020 uv run --locked --env-file .env --group ui streamlit run ui/orchestration_app.py --server.address 127.0.0.1
```

Windows에서는 터미널 2에 먼저 `$env:API_BASE_URL="http://127.0.0.1:8020"`을 설정하고 uv 명령을 실행한다.
화면/health에서 integration, 게시 비활성화 표시를 확인한다. 8000/8010 서버와 DB를 혼용하지 않는다.
같은 계정에서는 다른 PC/웹/서버의 생성을 중지한다. 단일 worker는 계정 전체의 독점 사용을 강제하지 못한다.

외부 저장 준비는 LIVE_PUBLICATION=enabled와 테스트 폴더·전용 시트·채널·권한 설정 후 재시작한다.
다만 위 비용 중단점은 그대로이며 그것을 피하기 위해 검증 플래그를 바꾸지 않는다.
설정 변경 전 승인 대상/저장 계획이 달라지는지 확인하고, 이미 승인된 작업을 임의로 이전하지 않는다.

## 비동기 API 계약(추가, 팀 공유 필요)

기본 Mock API 응답은 기존 snapshot이다. 실제 통합 서버는 긴 쓰기를 전용 단일 스레드에 전달한다.
새 오케스트레이터나 자동 재시도 큐가 아니라 기존 Workflow 호출을 감싼 전송 계층이다.

- POST /jobs: mode=integration, source=oliveyoung, fault=none. {task_id,status,result,error} 티켓을 빠르게 반환.
- POST /jobs/{id}/review 또는 /cancel, /reconcile: 동일한 티켓 형식.
- GET /tasks/{task_id}: RUNNING → COMPLETED(snapshot 포함) 또는 ERROR.
  COMPLETED는 **HTTP 실행 완료**이며 업무 SUCCEEDED를 뜻하지 않는다. result.status를 확인한다.
- 같은 request_id+같은 내용은 같은 티켓. 다른 내용/경로는 409. 실행 중 다른 쓰기는 409(큐에 쌓지 않음).
- 실행 중 GET /jobs 등은 빠르게 409+Retry-After를 반환한다. /health와 /tasks 조회는 계속 가능하다.
- 승인 티켓은 approver만 조회. trigger로 승인·취소·복구 불가.
- UI는 pending task_id와 같은 요청 ID를 유지한다. 상태 새로고침은 생성 요청 재제출이 아니다.
- GET /jobs/{id}/cost-pending/video: 비용 수동 확인 대기 중인 검증된 완료 MP4만 검토자에게 제공.

티켓은 프로세스 메모리 전용, 최대 512개다. 재시작 후 404일 때 자동 재제출/자동 생성 재개하지 않는다.
업무 DB/승인 원장/checkpoint를 조회하고 기존 작업 ID로 수동 대조한다. 처리 중 종료는 불명확으로 남을 수 있다.
정상 종료는 실행 중 worker가 끝난 후 DB를 닫는다. 강제 종료·노트북 절전은 안전한 복구를 보장하지 않는다.
B의 음성/후처리 상태 영속화와 durable worker는 별도 미완료다.

## 시험

tests/test_c_live.py는 티켓 재전송/내용 충돌/권한/긴 호출/네 gate/게시 차단/파일 변조/설정 실패를 검사한다.
진짜 외부 서비스를 호출하지 않는다. 실제 T1~T8 완료·실청구 확인·실제 MP4 품질 검증은 별도로 기록한다.

## 팀별 후속 작업

- A: 분석 실패 응답(analysis_unavailable)에서 전용 UI가 Candidate 검증으로 깨지지 않게 처리.
  이 브랜치는 A 파일을 고치지 않는다. C 전체 UI에서는 재분석/재선택/취소를 사용할 수 있다.
- B/C: 기능별 총 예산, 소수 비용, 거래 귀속 근거, 비용 확인 후 재개 계약.
- B: 후처리/음성/비용 기준점의 재시작 복원 또는 안전한 수동 처리.
- C: 실제 Drive/Sheets/Slack 권한 시험·보상 증빙, 실제 n8n 스케줄. 현 n8n 템플릿은 Mock 전용이다.
- 공동: 기본 API 계약을 바꾸지 않았지만 티켓 API와 영상 시험의 음성/음악 비활성 설정은 팀 공유 필요.

## 비용 확인 후 HITL4 이동 (B 제안, C 합의 필요)

`MANUAL_REQUIRED(credit_usage_unverified/missing_credit_usage)`에서 멈춘 완료 영상을 **다시 만들지 않고** HITL4로 옮긴다.
`/reconcile`은 바꾸지 않았다. 승인·게시를 대신하지 않으며 HITL4 영상 승인은 그대로 사람이 한다.

- `POST /jobs/{id}/cost-confirmation` (approver 토큰만, 비동기 티켓):
  `{request_id, operation_id, video_sha256, used_credits_exact, evidence}`
- 서버 확인: 비용 대기 상태, 같은 작업 ID·영상 버전, 승인 대상 영상 hash와 디스크 MP4 hash(cost-pending 검증 재사용).
- 기록: operations `<operation_id>:cost`(kind=cost)에 한 번만. 확인자·시각·정확한 소수 값·저장 정수(올림)·측정값·한도·근거.
  같은 요청 재전송은 같은 결과, 다른 내용·다른 hash·다른 작업 ID는 409.
- 한도 초과: `OVER_LIMIT` 기록 후 `MANUAL_REQUIRED(credit_over_limit)`, 게시 차단.
- 통과: `video_result.used_credits`를 확인값으로, `credit_usage_basis=reviewer_confirmed`, 기존 간선 poll_video → hitl4로 이동.
  기록 후 상태 이동 전에 끊기면 같은 요청을 다시 보내 이동만 마저 한다.
- `usage_basis="unverified"` 고정은 그대로다. 실행 시작부터 provider_verified로 통과시키지 않는다.

PowerShell 예시(토큰 값은 화면·로그에 남기지 않는다):

```powershell
$h=@{Authorization="Bearer $env:LOCAL_APPROVER_TOKEN"}
$b=@{request_id="cost-<job>";operation_id="<job>:video:1";video_sha256="<qa의 sha>";used_credits_exact=51.6;evidence="거래 내역: Kling … + Seed Audio …"}|ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8020/jobs/<job>/cost-confirmation -Headers $h -Body $b -ContentType "application/json; charset=utf-8"
```

## Google 토큰 자동 갱신

`GOOGLE_CLIENT_ID`·`GOOGLE_CLIENT_SECRET`·`GOOGLE_REFRESH_TOKEN`이 모두 있으면 `ExternalPublication.from_env()`가
1시간짜리 접근 토큰을 필요할 때 새로 받는다(`app/integrations/google_auth.py`). 없으면 기존 `GOOGLE_ACCESS_TOKEN`.

- 갱신 토큰은 **직접 만든 OAuth 클라이언트**로 받아야 한다. OAuth Playground 기본 클라이언트로 받은 갱신 토큰은 24시간 뒤 끊긴다.
- OAuth 동의 화면이 '테스트' 상태면 갱신 토큰은 7일 유효. 끊기면(`invalid_grant`) 다시 발급한다.
- 갱신 실패 시 빈 토큰 → 쓰기 전에 '인증 필요'로 멈춘다(재전송 없음). 토큰 값은 출력·기록하지 않는다.
- 쓰기 없이 확인: `uv run --locked --env-file .env python -m app.integrations.google_auth --check`
  (갱신 + 테스트 폴더 읽기·쓰기 가능 여부만 확인)

