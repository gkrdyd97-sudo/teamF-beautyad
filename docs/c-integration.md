# C 통합 작업 인계 — 2026-12-29

저장소: gkrdyd97-sudo/teamF-beautyad. 기준 dev: 521474a.
작업 브랜치: feat/orchestration-integration. 이전 teamF-kant 코드/브랜치는 이 작업에 포함하지 않는다.

## 충돌을 줄이기 위해 유지한 것

- app/shared/schemas.py·interfaces.py·contracts.py는 그대로다.
- app/collection, app/creative, app/video의 팀원 코드와 모든 기존 Mock 파일은 그대로다.
- 기존 graph.py와 Workflow를 확장했다. 별도 오케스트레이터를 만들지 않았다.
- 기본 FastAPI는 Mock만 실행한다. 환경변수만으로 A/B live 서비스가 자동 로드되지 않는다.
- 원격 팀원 브랜치를 병합하거나 push하지 않았다.

## 구현 범위

| 영역 | 구현/검증 |
|---|---|
| PostgreSQL | 동일 Store 메서드, 누적 상품 UNIQUE(source,product_id), 원자적 operation claim |
| migration | 001/002 적용 이력·checksum, 동시 DDL 잠금, 이미 적용한 파일 변경 거부 |
| Checkpointer | 공식 PostgresSaver setup, 동일 job/thread 재시작, 두 연결의 중복 승인 |
| SQLite | 파일 잠금으로 같은 업무 DB의 여러 Workflow 인스턴스 직렬화 |
| 승인 복구 | 마지막 반영 결정을 checkpoint에 보관, 원장과 일치하는 gate/완료 상태만 reconcile |
| API | 목록·취소·reconcile·검증 MP4 미리보기·품질 보고서·Swagger Bearer 인증 |
| HITL2 | 불완전한 분석도 재분석/상품 변경/취소 기회 제공. 가짜 자료 자동 승인 없음 |
| 영상 | 원자적 claim, 조회 간격·deadline, 공급자 작업 ID 대조, 비용 근거 구분 |
| 외부 adapter | Drive 업로드/hash 재조회, Sheets RAW 기록/재조회, Slack metadata 통지/재조회 |
| 보상 | 확정 실패일 때 확인된 결과만 Sheets→Drive 등 역순 정리. UNKNOWN은 보존·수동 처리 |
| Streamlit | 목록·4 HITL 폼·동일 요청 ID 재사용·결과·크레딧·오류·감사 로그 |
| 배포 | Docker 빌드, PostgreSQL override, 선택 UI 서비스, CI 전체 테스트 |

PostgreSQL session advisory lock은 우선 전체 Workflow를 직렬화하는 보수적인 구현이다.
업무 DB와 checkpoint는 하나의 원자적 트랜잭션이 아니다. 결과 불명확한 중간 서비스 노드는
reconcile로 다시 실행하지 않는다. 이 구현은 고처리량 다중 사용자 서비스 완성을 의미하지 않는다.

## 로컬 실행

```bash
cd /Users/hakyongjung/Documents/teamF-beautyad
uv sync --locked --group postgres --group ui
```

`.env.example`의 이름을 참고해 환경변수를 설정한다. .env는 자동 로드되지 않는다.
토큰은 로컬에서 랜덤하게 만들고, trigger와 approver에 서로 다른 값을 쓴다.

```bash
# 터미널 1: 환경변수 LOCAL_TRIGGER_TOKEN, LOCAL_APPROVER_TOKEN, LOCAL_APPROVER_ID 설정 후
uv run --locked python -m app.api

# 터미널 2: 같은 토큰 설정 후
uv run --locked --group ui streamlit run ui/orchestration_app.py
```

Swagger: http://127.0.0.1:8000/docs. Authorize에 토큰 값만 입력한다.
Streamlit: http://localhost:8501. UI는 API로만 작업하며 DB에 직접 접근하지 않는다.
새로운 테스트 DB에서 `uv run --locked python -m scripts.c_smoke`로 Mock 전체 경로를 시연할 수 있다.
이미 수집한 상품이 있으면 NO_NEW_PRODUCTS가 정상 결과다. 기존 DB를 지우지 말고 테스트 DB 경로를 새로 지정한다.

### PostgreSQL + Mock

WORKFLOW_BACKEND=postgres, DATABASE_URL을 설정하고 --group postgres를 설치한다.
CHECKPOINT_DATABASE_URL은 생략하면 같은 DB를 쓰되 별도 연결/테이블을 사용한다.

```bash
docker compose --profile postgres -f compose.yaml -f compose.postgres.yaml up -d --build postgres api
# Streamlit까지: 위 명령에 --profile ui 옵션과 ui 서비스를 추가한다.
```

Compose는 로컬 .env를 읽는다. DB 비밀번호에 URL 예약 문자를 쓰면 DATABASE_URL 작성 시 인코딩해야 한다.
운영 DB의 기존 이름과 충돌하지 않는 전용 DB를 사용한다. down -v는 실행하지 않는다.

## 외부 서비스 연결 전 확인

ExternalPublication은 기본 API에 연결하지 않았다. 직접 생성할 때 테스트 목적지·접근 토큰·
enable_writes=True가 필요하다. from_env는 ENABLE_EXTERNAL_WRITES=approved-test-only일 때만 쓰기를 허용한다.
Workflow 주입 시 mode="integration", poll_interval>=1을 명시한다. 초기 연결은 승인된 테스트 계정에서만 한다.

- Google Drive/Sheets 접근 가능한 단기 GOOGLE_ACCESS_TOKEN 또는 호출 가능한 토큰 공급자를 전달한다.
  자동 OAuth 로그인/서비스 계정 발급·권한 부여는 하지 않는다. GOOGLE_CREDENTIALS_PATH만으로 자동 연결되지 않는다.
- Drive: 허용된 VIDEO_ARTIFACT_ROOT 안의 실제 MP4, 승인 hash 일치, 최대 300 MiB.
  5 MiB 이하는 multipart, 초과 시 resumable 세션 생성 후 한 번의 PUT을 보낸다.
  업로드 응답 유실 후 자동 PUT/세션 재생성은 하지 않는다. 완성 객체 조회 또는 수동 대조로 전환한다.
- Sheets Results 탭 A:D는 operation_id/job_id/product_id/drive_file_id. 첫 1000행 미만만 지원한다.
  C 전용 append-only 테스트 탭을 사용하고 처리 중 수동 행 삽입/정렬은 하지 않는다.
  중복 행 또는 조회 한도 도달은 수동 대조한다. 보상은 해당 operation 행 값만 clear한다.
  시트 보상 실패 시 Drive도 보존하고 잔여 객체 목록을 남긴다.
- Slack: 테스트 채널, chat:write 및 해당 채널 history 조회 권한이 필요하다.
  최대 500개 메시지 범위에서 operation metadata를 확인한다. 조회 범위가 불완전하면 성공으로 처리하지 않는다.
- POST/PATCH/clear/delete는 자동 재시도하지 않는다. 조회는 최대 2회다.
- 배포 대상 변경은 HITL4 target hash에 포함되므로 이전 승인으로 새 목적지에 저장할 수 없다.
- B의 used_credits가 추정치라면 usage_basis="estimate"로 표시한다. 실제 값이 확인되지 않은
  integration 실행은 credit_usage_unverified로 수동 전환한다. provider_verified는 실청구 근거 확인 후만 지정한다.

## 내일 팀원에게 받을 것

원격 B 브랜치 feat/creative-video(aafd2c6)는 읽기만 했다. 이 dev에는 아직 A/B 실제 서비스가 없다.

| 담당 | 인계 요청 |
|---|---|
| A | 작업 브랜치, collect_products/analyze_product 샘플, 실패/빈 결과 구분, env 이름 |
| B | BeautyCreative/HiggsfieldVideo 생성 인자, 모델 이미지/상품 이미지 구분, artifact_root, 비용 실제/추정 근거 |
| 공동 | PDF 5컷/6구간 선택, 추가 상품·비교 이미지 메타데이터, 실제 테스트 계정·비용·외부 쓰기 승인 |

화장품 필드 확장안은 c-contract-proposal.md 및 examples/c/cosmetic-context.json에만 제안했다.
실제 Schema는 합의 전 변경하지 않는다. B .qa.json은 영상 옆 파일을 검증된 영상 경로를 통해 제공한다.

`app.orchestration.integration.contract_preflight()`는 서비스 함수를 호출하지 않고 인자 호환성만 확인한다.
병합 후 실제 생성 인자를 확인해 객체를 만든 뒤 `assemble(collection=..., creative=..., video=...,
publication=..., authorization="approved-test-only")`로 기존 Workflow에 주입한다. 이 함수도 새 그래프를 만들지 않는다.
호출 전 비용·계정·쓰기 승인은 별도로 받아야 한다. 기본 API factory를 live로 변경하는 작업은 하지 않았다.

## 시험과 증빙

```bash
uv run --locked python -m unittest discover -v
uv run --locked --group postgres --group ui python -m unittest discover -v
```

실제 PostgreSQL 테스트는 전용 로컬 beauty_c_test DB의 TEST_POSTGRES_DSN이 필요하다.
테스트별 임시 schema를 생성·정리하며 다른 DB에는 실행하지 못하도록 제한했다.
계정 없는 환경에서는 PG/UI 테스트를 skip하고 그 이유를 출력한다.

| 발제 | 검사 |
|---|---|
| T1 | 기존 4 interrupt + Streamlit 4 승인 + HTTP adapter 모의 경로 |
| T2 | 조기/최종 거절 및 발생 크레딧 보존 |
| T3 | 잘못된 근거·이미지·승인 특징·예산 및 불완전 분석 재검토 |
| T4 | 이벤트 재전송·출처별 누적 상품 중복 제거 |
| T5-a | 동일·동시 승인 / PostgreSQL 두 연결 / 요청 내용 충돌 |
| T5-b | trigger 승인 거부·위조 actor_id·stale hash / docs 인증 |
| T6 | 영상 제출 불명확 / Drive 응답 유실 후 operation 조회 |
| T7 | 확정 실패의 역순 보상 및 재조회 |
| T8 | 보상 실패·Slack 결과 불명확을 수동 처리 |

T5-a/b 표기는 현재 starter 시험의 구분안이다. 최종 발제 원문과 대조해 확정한다.
테스트 통과는 실서비스 외부 증빙을 대신하지 않는다. 실제 검증 내역은 evidence/c-integration-results.md.

## 참고한 공식 문서

- https://docs.langchain.com/oss/python/langgraph/interrupts
- https://docs.langchain.com/oss/python/integrations/checkpointers
- https://developers.google.com/workspace/drive/api/guides/manage-uploads
- https://developers.google.com/workspace/drive/api/guides/search-files
- https://developers.google.com/workspace/sheets/api/reference/rest/v4/spreadsheets.values/append
- https://docs.slack.dev/reference/methods/chat.postMessage/
