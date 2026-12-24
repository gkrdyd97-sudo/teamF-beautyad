# TeamF Beauty Commerce AX — 3인 공통 스타터 v0.3

2026-12-24 기준 새 저장소의 1차 기반. 기존 4단계 HITL 계약을 재사용하고, 상품 선택 이후 상세 분석하도록 변경했다. **실제로 실행되는 범위는 Mock 전용**이다. 영상, Google, Slack, 랭킹, LLM의 실서비스 호출은 하지 않는다.

## 주말 작업 시작: 세 명 모두 동일한 명령

Python 3.12 또는 3.13, uv 설치 필요. GitHub clone 후 루트에서:

```bash
uv sync --locked
uv run --locked python -m unittest discover -v
uv run --locked python -m scripts.demo
uv run --locked python -m scripts.demo --interactive
```

마지막 명령은 사람이 각 승인에서 직접 입력한다. 자동 데모의 승인은 Mock만의 자동 테스트이며 실제 승인 대신 사용할 수 없다.

### 실패 시나리오 빠른 실습

```bash
uv run --locked python -m scripts.demo --fault bad_analysis
uv run --locked python -m scripts.demo --fault video_timeout
uv run --locked python -m scripts.demo --fault drive_timeout
uv run --locked python -m scripts.demo --fault sheets_fail
uv run --locked python -m scripts.demo --fault compensation_fail
```

## FastAPI 실행

```bash
cp .env.example .env
uv run python -m scripts.init_env
set -a
source .env
set +a
uv run --locked python -m app.api
```

로컬 API: http://127.0.0.1:8000/health  
인증이 필요한 Swagger UI 대신 아래 curl, 또는 인증 헤더를 지정할 수 있는 API 클라이언트 사용. 토큰은 절대 캡처·Git 커밋 금지.

```bash
curl -s -X POST http://127.0.0.1:8000/jobs \
  -H "Authorization: Bearer $LOCAL_TRIGGER_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"request_id":"weekend-001","source":"oliveyoung","limit":20,"mode":"mock"}'
```

응답의 job_id 및 review_id, stage, target_hash를 사용. 전체 승인 요청 예시는 [API 사용법](docs/api.md).

기존에 같은 출처의 Mock 상품을 수집했다면 다른 request_id라도 신규 상품이 없을 수 있다. 이는 정상 동작이다. 데모 스크립트는 매번 독립 메모리 DB를 사용한다. 영속 DB에서 다시 실험할 때는 별도 DB 파일을 사용하고 기존 기록을 삭제하지 않는다.

## 3인 담당 구분

| 담당 | 수정할 파일 | 계약 |
|---|---|---|
| A 상품 수집·분석 | app/collection/service.py 및 A 전용 하위 파일 | collect_products → Product 목록, analyze_product → Candidate |
| B 광고 대본·영상 | app/creative/service.py, app/video/service.py 및 B 전용 하위 파일 | generate_script → AdScript, submit_video/get_video_status → VideoResult |
| C 정학용 | app/shared, app/orchestration, app/database, app/api, app/integrations, n8n, CI | DB, 4 HITL, 통합·외부 저장·장애 복구 |

A/B는 기존 Mock 구현을 보존하고 각자 service.py에 실제 구현을 작성한다. 공통 계약 변경은 C에게 먼저 합의한다. Verified 데이터 자체는 A가 제공한 분석 데이터에서 **서버가 HITL 2 승인 기록을 검증한 후** 공통 함수를 통해 확정한다. A가 임의로 승인 기록을 만드는 것은 금지.

## GitHub 새 저장소

이 스타터에는 기존 Git 이력·API 키·가상환경·운영 DB·영상 파일이 들어있지 않다. 새 private 저장소를 만들고 최초 커밋을 올린다. 상세: [주말 협업 안내](docs/weekend-handoff.md).

## n8n / Docker

Docker Compose 템플릿 및 n8n Schedule workflow 제공. 로컬 Mock Python 테스트와는 별개이며 이 환경에서 Docker/n8n 실제 기동·Import 검증은 수행하지 않았다. [n8n 설정](n8n/README.md).

## 폴더 구조

```
app/shared/           공통 모델, 승인·검증 규칙, Protocol
app/collection/       A: 랭킹·상세 분석 (Mock / 실제 구현 자리)
app/creative/         B: 대본 및 프롬프트 (Mock / 실제 구현 자리)
app/video/            B: 영상 제출·상태 조회 (Mock / 실제 구현 자리)
app/orchestration/    C: 실제 LangGraph StateGraph, Checkpointer, HITL
app/database/         C: 로컬 업무 저장소
app/api/              C: FastAPI 경계
app/integrations/     C: 외부 발행 Mock adapter
db/                   PostgreSQL 초기 DDL 초안
n8n/                  Schedule Trigger 템플릿
tests/                독립 테스트·통합 테스트
docs/                 공통 업무 설계·계약·주말 계획·복구
evidence/             실제 실행한 Mock 테스트 결과
```

## 완료와 미완료

- **실행 검증 완료**: LangGraph 4 HITL interrupt/resume, 파일 SQLite Checkpointer 재개, 누적 DB 중복 검사, 승인 ID/hash/권한/중복 검사, Mock 광고/영상/Drive/Sheets/Slack, Mock 장애 복구.
- **미완료**: A/B 실제 수집·LLM·Higgsfield, C 실제 Drive/Sheets/Slack 및 PostgreSQL Adapter, n8n 실제 Trigger, 실제 T1~T8 증거와 최종 보고·배포.
- 로컬 단일 프로세스 Mock. 실제 외부 변경에 대한 exactly-once·다중 Worker 운영·DB와 Checkpoint 원자성을 보장하지 않는다. 불일치/결과 불명확한 실행은 자동 재개하지 않는다.
