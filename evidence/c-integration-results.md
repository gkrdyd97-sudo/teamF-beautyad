# C 통합 검증 기록 — 2026-12-29

저장소: teamF-beautyad / 기준 dev 521474a / 작업 feat/orchestration-integration.
Mock/실제 외부 서비스 결과를 혼동하지 않도록 범위를 구분한다.

## 실행 결과

| 검사 | 관측 결과 |
|---|---|
| 수정 전 기준 | uv run --locked python -m unittest discover -v : 기존 26개 통과 |
| 확장 초기 재시험 | checkpoint 반영 후 영수증 누락 복구 테스트 1개 실패. make_review가 decision을 초기화해 적용 판별을 못 한 원인 확인 |
| 수정 | last_decision을 checkpoint에 보존하고 승인 원장의 request/record와 전체 대조하도록 수정 |
| 최종 전체 시험 | TEST_POSTGRES_DSN을 전용 로컬 DB로 지정, uv run --locked --group postgres --group ui python -m unittest discover -v : 51개 전부 통과, skip 없음 |
| 필수 기본 명령 | uv run --locked python -m unittest discover -v : 51개 중 49개 통과, TEST_POSTGRES_DSN 미설정으로 PG 2개 skip. UI 선택 의존성은 설치된 환경 |
| 잠금 파일 | uv lock --check --offline : Resolved 74 packages, 성공 |
| 코드 공백 검사 | git diff --check : 출력 없음, 성공 |
| 팀원 영역 보존 | git diff --name-only -- app/shared app/collection app/creative app/video mocks : 출력 없음 |
| PostgreSQL | 격리 pgvector/pgvector:pg17 컨테이너. 업무 테이블·migration·공식 PostgresSaver 정상 실행 |
| PostgreSQL 재개 | 연결 재생성 후 동일 review 유지. 두 Workflow 연결의 동일 승인 응답 일치 |
| Streamlit | AppTest로 작업 생성·HITL1/2/3/4 실제 폼 조작, API TestClient 연결, SUCCEEDED 확인 |
| HTTP 모의 외부 서비스 | Drive 업로드/hash 확인/중복·응답 유실 조회, resumable 업로드, Sheets RAW 기록·clear, Slack metadata 조회 |
| 역순 보상 | Slack 확정 거부 시 Sheets→Drive 보상. 시트 보상 실패 시 Drive 보존·잔여 객체 기록 |
| Docker 설정 | compose.yaml + compose.postgres.yaml + postgres/ui profiles config --quiet 성공 |
| Docker 빌드 | beautyad-c-integration:local 이미지 빌드 성공, Python 3.12 + locked postgres/ui 의존성 |
| Docker Mock E2E | PostgreSQL backend API에서 scripts.c_smoke: 4 HITL→SUCCEEDED, trigger/승인 재전송·결과 조회 PASS |
| Docker 재시작 | HITL1 대기 작업 생성 후 API 컨테이너 재시작. 같은 job/thread에서 HITL2로 재개 PASS |
| Docker UI | /_stcore/health : ok |
| n8n | 독립 n8n 3.5.8 컨테이너에 비활성 schedule-mock.json 1개 import 성공 |

Streamlit AppTest의 MainThread missing ScriptRunContext 경고는 있었으나 테스트 exception과 실패는 없었다.
실제 계정 자격증명은 사용하지 않았다. 테스트 PostgreSQL의 사용자/DB는 전용 beauty_c_test로 제한했고
각 테스트의 임시 schema만 정리했다. 임시 컨테이너는 검증 후 중지·자동 제거한다.

## 미검증 — 최종 제출 증거로 대체하면 안 되는 항목

- 실제 A의 올리브영/쿠팡 접근 및 분석 정확도.
- B의 실제 LLM/Higgsfield 생성, 실제 MP4 품질, 실청구 크레딧.
- 실제 Google 계정의 Drive 업로드·권한·저장 결과와 Sheets 행 재조회.
- 실제 Slack 테스트 채널 발송·조회·권한.
- 실제 n8n 13:00 KST 스케줄 실행 및 Credential 연결.
- 실제 외부 서비스 장애를 주입한 보상·복구 증빙.
- GitHub Actions 원격 실행 및 Windows 실행.
- 백그라운드 worker·사용자별 로그인/작업별 권한. 현재는 동기 실행과 로컬 역할 토큰이다.

T1~T8 모의 시험의 성공을 실서비스 E2E 성공으로 보고하지 않는다. T5 하위 시험 구분은 발제 원문과 최종 대조한다.

## 통합 준비 추가 검증 — 2026-12-29

- origin fetch 후 B 참조는 ceee8ad. dev는 521474a이며 브랜치 병합·커밋·푸시는 수행하지 않았다.
- `scripts.c_rehearsal` 추가. 메모리 전용 Workflow와 FastAPI TestClient로만 실행한다.
  실제 토큰·환경 DB·외부 서비스는 사용하지 않고 가상 승인 요청만 자동 수행한다.
- T1/T2/T3/T4/T5-a/T5-b/T6-a/T6-b/T7/T8 총 10개 모의 경로: **10/10 PASS**.
- 이번 실행 결과: `artifacts/rehearsal/20261229T051226Z-2b63ecf0/`.
  summary.md와 results.json에 요청 요약·실행 ID·승인/작업 기록과 실제 API 미검증 표시를 저장했다.
  해당 폴더는 git 제외 대상이다. 삭제하지 않은 로컬 실행 자료이며 원격 제출 증빙이 아니다.
- 새 도구 테스트 3개: 전체 모의 경로, 실패를 FAIL로 보존, 기존 결과 덮어쓰기 차단 및 비밀정보 제외 확인.
- 전체 재시험: `uv run --locked python -m unittest discover -v` → **54개 중 52개 통과, PostgreSQL 2개 skip**.
  이번 추가 작업에서는 PostgreSQL DSN을 지정하지 않았고 기존 51개 전체 PG 시험을 재수행하지 않았다.
- `git diff --check` 통과. 공통 계약·A/B 담당 영역·기존 Mock에 추가 변경 없음.
- B chain 조회의 후속 생성·ID 변경, 추정 크레딧, 이미지 조건과 C 계약 충돌은
  `docs/integration-day-checklist.md`에 남겼다. 실제 호출 없이 소스만 확인했으며 해결 완료를 주장하지 않는다.
