# Beauty Commerce AI

> C 통합 브랜치 실행·검증·미완료 범위: [docs/c-integration.md](docs/c-integration.md).
> 기본 API는 Mock 전용이며 PostgreSQL은 저장 backend로 선택 가능하다. 아래 기술 스택/전체 흐름은 최종 목표도 포함한다.
> 통합 전 준비·팀원 연결 문제·실제 시험 계획: [docs/integration-day-checklist.md](docs/integration-day-checklist.md).
> 로컬 Mock 리허설: `uv run --locked python -m scripts.c_rehearsal` (실제 외부 호출 없음).
> A/B 머지 후 별도 실제 통합 서버·비동기 승인 준비: [docs/live-integration.md](docs/live-integration.md).
> 실제 계정/비용/사용권 승인 필요. 기본 API는 계속 Mock이며, 새 진입점도 비용 검증 미완료 시 수동 확인에서 멈춥니다.

> AI 기반 뷰티 상품 분석 및 광고 영상 제작 자동화 시스템

## 1. 프로젝트 개요

Beauty Commerce AI는 뷰티 상품 랭킹 데이터를 기반으로
상품 수집, 특징 분석, 광고 기획, 영상 제작 및 결과 관리를
자동화하는 AX(AI Transformation) 프로젝트입니다.

LangGraph 기반의 상태 관리와 4단계 HITL(Human-in-the-Loop)을
통해 AI의 판단과 사람의 검토를 결합하고,
외부 서비스 연동 과정에서 발생하는 중복 실행 및 오류를 관리합니다.

### 프로젝트 목표

- 뷰티 인기 상품 수집 및 분석 자동화
- 누적 DB 기반 상품 중복 처리
- 검증된 상품 특징 및 이미지 기반 광고 콘텐츠 생성
- AI 광고 영상 제작 자동화
- 사람의 승인을 통한 콘텐츠 품질 및 제작 비용 관리
- 외부 서비스 연동 및 결과 검증
- 장애 복구 및 감사 로그를 통한 안정적인 AX 시스템 구축

---

## 2. 기술 스택

| 구분 | 기술 | 역할 |
|---|---|---|
| Language | Python | 전체 애플리케이션 개발 |
| Backend | FastAPI | API 및 인증, 요청 검증 |
| Frontend | Streamlit | 사용자 화면 및 승인 인터페이스 |
| Orchestration | LangGraph | 전체 워크플로우 및 상태 관리 |
| Workflow | n8n | 스케줄 트리거 |
| Database | PostgreSQL | 상품 및 업무 데이터 관리 |
| Local Mock DB | SQLite | 개발 및 Mock 검증 |
| Validation | Pydantic | 공통 데이터 스키마 검증 |
| AI | LLM API | 상품 특징 분석 및 광고 기획 |
| Video Generation | Higgsfield | AI 광고 영상 제작 |
| Storage | Google Drive | 최종 영상 저장 |
| Reporting | Google Sheets | 광고 제작 결과 기록 |
| Notification | Slack | 작업 완료 및 결과 통지 |
| DevOps | Docker, Docker Compose | 실행 환경 구성 |
| Collaboration | GitHub | 브랜치 관리 및 협업 |
| Package Manager | uv | Python 의존성 관리 |

---

## 3. 시스템 아키텍처

```mermaid
flowchart TD
    USER[사용자] <--> UI[Streamlit]

    UI <-->|REST API| API[FastAPI]

    N8N[n8n Schedule Trigger] --> API

    API --> GRAPH[LangGraph Orchestrator]

    GRAPH <--> DB[(PostgreSQL)]
    GRAPH <--> CP[Checkpointer]

    GRAPH --> A[상품 수집 및 분석]
    GRAPH --> B[AI 광고 기획]
    GRAPH --> C[Higgsfield 영상 제작]

    GRAPH --> DRIVE[Google Drive]
    GRAPH --> SHEETS[Google Sheets]
    GRAPH --> SLACK[Slack]
```

### 아키텍처 설계 원칙

- FastAPI는 요청 접수와 인증 및 입력 검증을 담당합니다.
- LangGraph는 전체 업무 실행 순서와 조건 분기를 관리합니다.
- PostgreSQL은 상품, 승인, 실행 기록 및 외부 작업 정보를 관리합니다.
- Checkpointer는 중단된 워크플로우의 실행 상태를 복구합니다.
- Streamlit은 사용자 입력, 승인 및 결과 표시를 담당합니다.
- n8n은 스케줄 기반 작업 실행을 담당합니다.
- 외부 API는 공통 인터페이스를 기반으로 연결합니다.
- AI는 분석과 콘텐츠 생성을 담당하며, 실행 권한은 시스템이 통제합니다.

---

## 4. 전체 프로젝트 워크플로우

```mermaid
flowchart TD
    START([n8n 매일 오후 1시 실행])
    START --> API[FastAPI 작업 생성]
    API --> DUP{중복 실행 여부}

    DUP -->|중복| EXIST([기존 작업 반환])
    DUP -->|신규| COLLECT

    subgraph S1["1. 상품 수집"]
        COLLECT[올리브영 또는 쿠팡 뷰티 랭킹 수집]
        COLLECT --> VALIDATE[Schema 검증 및 Product ID 추출]
        VALIDATE --> FILTER[누적 DB 중복 제거]
        FILTER --> NEW{신규 상품 존재?}
        NEW -->|있음| DB[신규 상품 DB 저장]
        NEW -->|없음| NO_NEW([정상 종료])
    end

    DB --> H1{HITL 1 - 상품 선택}
    H1 -->|승인| DETAIL
    H1 -->|재선택| DB

    subgraph S2["2. 선택 상품 분석"]
        DETAIL[선택 상품 상세 정보 수집]
        DETAIL --> FEATURES[AI 상품 특징 추출]
        DETAIL --> IMAGES[상품 이미지 수집]
        FEATURES --> VERIFY[특징 및 이미지 구조화]
        IMAGES --> VERIFY
    end

    VERIFY --> H2{HITL 2 - 특징 및 이미지 선택}
    H2 -->|재분석| DETAIL
    H2 -->|승인| VF

    subgraph S3["3. AI 광고 기획"]
        VF[Verified Features 및 Verified Images 확정]
        VF --> SCRIPT[AI 광고 대본 및 콘티 생성]
        SCRIPT --> PROMPT[영상 제작용 프롬프트 생성]
        PROMPT --> CHECK[Schema 및 제작 비용 검증]
    end

    CHECK --> H3{HITL 3 - 대본 및 제작 비용 승인}
    H3 -->|수정| SCRIPT
    H3 -->|승인| VIDEO

    subgraph S4["4. AI 광고 영상 제작"]
        VIDEO[Higgsfield 영상 생성 요청]
        VIDEO --> ID[영상 요청 ID 기록]
        ID --> POLL[생성 상태 조회]
        POLL -->|진행 중, 허용 한도 내| POLL
        POLL -->|완료| TEMP[임시 영상 및 크레딧 기록]
    end

    TEMP --> H4{HITL 4 - 최종 영상 승인}
    H4 -->|수정| SCRIPT
    H4 -->|승인| DRIVE

    subgraph S5["5. 외부 서비스 연동"]
        DRIVE[Google Drive 최종 영상 업로드]
        DRIVE --> D_CHECK{Drive 결과 재조회}
        D_CHECK -->|성공| SHEETS[Google Sheets 결과 기록]
        SHEETS --> S_CHECK{Sheets 결과 재조회}
        S_CHECK -->|성공| SLACK[Slack 완료 통지]
        SLACK --> FINAL{최종 결과 확인}
        FINAL -->|성공| SUCCESS([SUCCEEDED])
    end

    H1 -->|최종 거절| REJECTED([REJECTED])
    H2 -->|최종 거절| REJECTED
    H3 -->|최종 거절| REJECTED
    H4 -->|최종 거절 및 비용 기록| REJECTED

    D_CHECK -->|실패 또는 불명확| RECOVERY
    S_CHECK -->|실패 또는 불명확| RECOVERY
    FINAL -->|실패 또는 불명확| RECOVERY
    POLL -->|결과 불명확| MANUAL

    subgraph S6["6. 장애 복구"]
        RECOVERY[실제 외부 작업 결과 재확인]
        RECOVERY --> SAFE{안전한 대응 가능?}
        SAFE -->|보상 가능| COMP[보상 작업 실행]
        COMP --> VERIFIED{보상 후 재조회}
        VERIFIED -->|성공| COMPENSATED([COMPENSATED])
        VERIFIED -->|실패| MANUAL([MANUAL_REQUIRED])
        SAFE -->|복구 불가 또는 결과 불명확| MANUAL
        SAFE -->|모든 결과 성공 확인| SUCCESS
    end

    classDef review fill:#713F12,stroke:#EAB308,color:#FFFFFF
    classDef success fill:#14532D,stroke:#22C55E,color:#FFFFFF
    classDef failure fill:#7F1D1D,stroke:#EF4444,color:#FFFFFF

    class H1,H2,H3,H4 review
    class SUCCESS,COMPENSATED,NO_NEW success
    class REJECTED,MANUAL failure
```

---

## 5. HITL 승인 구조

본 프로젝트는 4단계 HITL을 통해
AI의 생성 결과와 외부 서비스 실행을 통제합니다.

| 단계 | 승인 대상 | 승인 이후 실행 |
|---|---|---|
| HITL 1 | 광고 제작 대상 상품 | 선택 상품 상세 분석 |
| HITL 2 | 상품 특징 및 이미지 | Verified Features 확정 및 광고 기획 |
| HITL 3 | 광고 대본, 프롬프트 및 제작 비용 | Higgsfield 영상 생성 |
| HITL 4 | 최종 영상 및 외부 저장 계획 | Drive, Sheets, Slack 연동 |

### 핵심 승인 정책

- HITL 1 이전에는 전체 상품의 상세 분석을 수행하지 않습니다.
- HITL 2에서 선택한 특징과 이미지만 광고 기획에 사용합니다.
- HITL 3 승인 이전에는 영상 제작을 실행하지 않습니다.
- HITL 4 승인 이전에는 최종 외부 저장 및 완료 통지를 실행하지 않습니다.
- 영상 수정 요청 시 광고 프롬프트 생성 단계로 돌아갑니다.
- 영상 재제작 시 HITL 3을 통해 제작 비용을 다시 승인받습니다.
- 승인 결과, 승인자, 승인 시각 및 승인 대상 정보를 기록합니다.

---

## 6. 팀원 및 역할 분담

### A. 상품 수집 및 분석

담당자: [팀원 이름]

#### 담당 기능

- 올리브영 또는 쿠팡 뷰티 랭킹 수집
- Product ID 추출 및 상품 데이터 정제
- 상품 후보 목록 생성
- 선택 상품 상세 정보 수집
- AI 상품 특징 분석
- 상품 이미지 및 근거 데이터 수집
- Verified Features 및 Verified Images 처리
- 상품 수집 및 분석 기능 테스트

#### 주요 작업 경로

```text
app/collection/
```

#### 주요 산출물

- Product 목록
- ProductDetail
- Extracted Features
- Product Images
- 상품 특징 및 이미지 분석 결과

---

### B. AI 광고 기획 및 영상 제작

담당자: [팀원 이름]

#### 담당 기능

- Verified Features 및 Images 기반 광고 기획
- AI 광고 대본 생성
- 광고 콘티 및 영상 프롬프트 생성
- 사용자 수정 요청 반영
- Higgsfield API 연동
- AI 영상 생성 및 상태 조회
- 임시 영상 및 크레딧 정보 반환
- 광고 기획 및 영상 제작 기능 테스트

#### 주요 작업 경로

```text
app/creative/
app/video/
```

#### 주요 산출물

- AdScript
- Video Prompt
- VideoRequest
- VideoResult
- 임시 영상 및 제작 비용 정보

---

### C. 시스템 아키텍처 및 통합

담당자: 정학용

#### 담당 기능

- 프로젝트 전체 아키텍처 설계
- 공통 데이터 스키마 및 인터페이스 정의
- FastAPI 기반 백엔드 구축
- PostgreSQL 및 누적 DB 중복 관리
- LangGraph Orchestration
- Checkpointer 및 실행 상태 관리
- 4단계 HITL 구현
- 승인 무결성 및 중복 실행 방지
- n8n Schedule Trigger 연동
- Google Drive 연동
- Google Sheets 연동
- Slack 연동
- 장애 복구 및 보상 트랜잭션
- 감사 로그 및 통합 테스트
- GitHub 협업 및 배포 환경 관리

#### 주요 작업 경로

```text
app/api/
app/database/
app/orchestration/
app/shared/
app/integrations/
db/
n8n/
```

---

### 공통 UI 개발

기술: Streamlit

담당자: 팀 내 확정 예정

#### 구현 화면

- 작업 현황 대시보드
- 상품 선택 화면
- 상품 특징 및 이미지 선택 화면
- 광고 대본 및 제작 비용 승인 화면
- 최종 영상 검토 및 승인 화면
- 최종 제작 결과 화면
- 실행 로그 및 오류 확인 화면

Streamlit은 FastAPI를 통해 서버와 통신하며,
직접 데이터베이스를 변경하거나 승인 정책을 결정하지 않습니다.

실행 방법은 [docs/ui.md](docs/ui.md)를 참고합니다.

---

## 7. 담당자 간 데이터 흐름

```mermaid
flowchart TD
    A[상품 수집 및 분석 담당]
    C[정학용 - LangGraph Orchestrator]
    B[광고 기획 및 영상 제작 담당]

    A -->|Product 목록 및 분석 결과| C

    C -->|선택된 상품 및 분석 요청| A

    C -->|Verified Features 및 Images| B

    B -->|광고 대본 및 프롬프트| C

    C -->|승인된 VideoRequest| B

    B -->|VideoResult 및 크레딧| C

    C --> EXT[Drive / Sheets / Slack]
```

| 데이터 | 역할 |
|---|---|
| Product | 상품 기본 정보 |
| ProductDetail | 상품 상세 정보 및 근거 |
| ExtractedFeature | AI가 추출한 상품 특징 |
| VerifiedFeature | 사람이 승인한 상품 특징 |
| VerifiedImage | 사람이 승인한 상품 이미지 |
| AdScript | 광고 대본, 콘티 및 영상 프롬프트 |
| VideoRequest | 승인된 영상 제작 요청 |
| VideoResult | 영상 생성 결과 및 비용 정보 |
| FinalResult | 최종 외부 저장 결과 |

공통 데이터 계약은 다음 파일을 기준으로 합니다.

```text
app/shared/schemas.py
app/shared/contracts.py
app/shared/interfaces.py
docs/contracts.md
```

---

## 8. 프로젝트 디렉토리 구조

```text
teamF-beauty-ax/
├── app/
│   ├── api/                  # FastAPI
│   ├── collection/           # 상품 수집 및 분석
│   ├── creative/             # 광고 기획
│   ├── video/                # 영상 제작
│   ├── database/             # DB 및 작업 기록
│   ├── orchestration/        # LangGraph 및 HITL
│   ├── integrations/         # 외부 서비스 연동
│   └── shared/               # 공통 데이터 계약
│
├── db/                       # PostgreSQL 스키마
├── n8n/                      # n8n 워크플로우
├── mocks/                    # Mock 입력 및 출력 데이터
├── scripts/                  # 실행 및 검증 스크립트
├── tests/                    # 테스트 코드
├── evidence/                 # 테스트 결과 증거
├── docs/                     # 프로젝트 설계 문서
│
├── .github/workflows/        # CI 테스트 설정
├── AGENTS.md                 # AI 코딩 및 협업 지침
├── README.md
├── Dockerfile
├── compose.yaml
├── pyproject.toml
├── uv.lock
├── .env.example
└── .gitignore
```

Streamlit 구현 시 `ui/` 디렉토리를 추가할 예정입니다.

---

## 9. 시스템 상태 관리

| 상태 | 의미 |
|---|---|
| COLLECTING | 상품 수집 |
| FILTERING | 상품 필터링 |
| WAITING_SELECTION | HITL 1 대기 |
| WAITING_ANALYSIS | HITL 2 대기 |
| WAITING_SCRIPT_APPROVAL | HITL 3 대기 |
| VIDEO_SUBMITTING | 영상 제작 요청 |
| VIDEO_PROCESSING | 영상 제작 진행 |
| WAITING_VIDEO_APPROVAL | HITL 4 대기 |
| SAVING | 외부 서비스 저장 |
| RECOVERING | 장애 복구 진행 |
| SUCCEEDED | 전체 작업 완료 |
| NO_NEW_PRODUCTS | 신규 상품 없음 |
| REJECTED | 사용자 최종 거절 |
| FAILED | 작업 실패 |
| COMPENSATED | 보상 처리 완료 |
| MANUAL_REQUIRED | 운영자 확인 필요 |

---

## 10. 장애 복구 및 보상 트랜잭션

외부 서비스의 부분 성공 및 실패 상황을 고려하여
안전한 보상 트랜잭션을 설계합니다.

### 예시

```text
Google Drive 업로드 성공
        ↓
Google Sheets 기록 실패
        ↓
외부 작업 결과 재확인
        ↓
안전한 Drive 파일 정리
        ↓
보상 결과 재조회
        ↓
COMPENSATED
```

자동 복구가 불가능한 경우에는
`MANUAL_REQUIRED` 상태로 전환하고
오류 원인 및 외부 작업 식별자를 기록합니다.

### 주요 안전 정책

- 동일 이벤트 및 승인 요청 중복 실행 방지
- 상품 출처와 Product ID 기반 중복 처리
- 외부 요청 Timeout 발생 시 결과 재확인
- 외부 변경 전 승인 확인
- 무한 재시도 방지
- 해당 작업이 생성한 테스트 객체만 보상 처리
- 승인 및 작업 변경 이력 기록
- 영상 생성 비용의 무조건적인 환급을 가정하지 않음

---

## 11. 테스트 시나리오

| ID | 테스트 내용 |
|---|---|
| T1 | 정상 워크플로우 전체 실행 |
| T2 | 사용자 승인 거절 |
| T3 | 잘못된 입력 및 LLM 출력 검증 |
| T4 | 동일 이벤트 중복 실행 방지 |
| T5-A | 동일 승인 중복 요청 방지 |
| T5-B | 권한 없는 승인 요청 차단 |
| T6 | 외부 API 오류 및 Timeout 대응 |
| T7 | 부분 성공 후 보상 처리 성공 |
| T8 | 보상 처리 실패 및 수동 복구 전환 |

현재 공통 스타터 기준으로 Mock 테스트 26개가 통과했습니다.

실제 외부 서비스 연동 이후 별도의 통합 테스트와
외부 결과 재조회 검증을 수행할 예정입니다.

---

## 12. 개발 환경 및 실행 방법

### 프로젝트 Clone

```bash
git clone https://github.com/hakyongjung/teamF-beauty-ax.git
cd teamF-beauty-ax
```

### 의존성 설치

Python 3.12 또는 3.13 및 uv가 필요합니다.

```bash
uv sync --locked
```

### 테스트

```bash
uv run python -m unittest discover -v
```

### Mock 워크플로우 실행

```bash
uv run python -m scripts.demo
```

### 직접 HITL 승인 테스트

```bash
uv run python -m scripts.demo --interactive
```

### FastAPI 실행

```bash
cp .env.example .env
uv run python -m scripts.init_env

set -a
source .env
set +a

uv run python -m app.api
```

### Docker Compose 실행

```bash
docker compose up -d --build
```

Docker와 n8n 설정은 실제 배포 환경에서 추가 검증이 필요합니다.

---

## 13. GitHub 협업 전략

본 프로젝트는 dev 브랜치를 기본 개발 브랜치로 사용합니다.

```mermaid
flowchart BT
    A[feat/collection-analysis] -->|PR| DEV[dev]
    B[feat/creative-video] -->|PR| DEV
    C[feat/orchestration-integration] -->|PR| DEV
    UI[feat/streamlit-ui] -->|PR| DEV

    DEV -->|최종 검증| MAIN[main]
```

| 브랜치 | 목적 |
|---|---|
| main | 최종 제출 및 안정 버전 |
| dev | 공통 개발 및 통합 |
| feat/collection-analysis | 상품 수집 및 분석 |
| feat/creative-video | 광고 기획 및 영상 제작 |
| feat/orchestration-integration | 전체 시스템 통합 |
| feat/streamlit-ui | 사용자 인터페이스 |

### 협업 규칙

- 모든 개발 브랜치는 dev를 기준으로 생성합니다.
- 개발 완료 후 dev 브랜치를 대상으로 Pull Request를 생성합니다.
- main과 dev에 직접 Push하지 않습니다.
- 담당자의 작업 영역을 존중합니다.
- 공통 스키마 변경은 팀원 간 합의 후 진행합니다.
- 기존 Mock 구현을 유지합니다.
- 실제 기능은 service.py에 구현합니다.
- 테스트 실행 결과 및 미구현 사항을 PR에 기록합니다.
- API Key, Token 및 .env 파일은 커밋하지 않습니다.

---

## 14. 개발 일정

| 기간 | 개발 내용 |
|---|---|
| 12월 24~25일 | 공통 아키텍처 및 데이터 계약 설계 |
| 12월 26~27일 | 담당자별 기능 독립 개발 |
| 12월 28일 | 전체 시스템 통합 |
| 12월 29일 | 실제 외부 서비스 및 T1~T8 검증 |
| 12월 30일 | 최종 문서, 발표 및 제출 |

---

## 15. 주요 프로젝트 문서

| 문서 | 설명 |
|---|---|
| docs/problem.md | 문제 정의 및 자동화 범위 |
| docs/architecture.md | 전체 시스템 아키텍처 |
| docs/contracts.md | 공통 데이터 및 함수 계약 |
| docs/api.md | FastAPI 사용 방법 |
| docs/tools.md | 외부 서비스 연동 명세 |
| docs/weekend-handoff.md | 팀원별 개발 및 협업 안내 |
| docs/runbook.md | 장애 발생 시 복구 절차 |
| docs/report.md | 프로젝트 검증 보고서 |
| docs/contributions.md | 팀원별 기여 기록 |
| AGENTS.md | AI 기반 코드 작성 및 개발 규칙 |

---

## 16. 현재 개발 현황

### 구현 및 검증 완료

- [x] 전체 아키텍처 설계
- [x] 공통 데이터 스키마 및 인터페이스
- [x] FastAPI Mock API
- [x] LangGraph StateGraph
- [x] 4단계 HITL 중단 및 재개
- [x] SQLite Checkpointer
- [x] 상품 중복 제거
- [x] 승인 및 중복 요청 검증
- [x] Mock 워크플로우
- [x] Mock 장애 복구 및 보상 처리
- [x] Mock 테스트 26개 통과

### 구현 및 검증 예정

- [ ] 실제 뷰티 랭킹 수집
- [ ] 실제 AI 상품 특징 분석
- [ ] 실제 AI 광고 대본 및 프롬프트 생성
- [ ] Higgsfield 영상 제작
- [ ] PostgreSQL 연결
- [ ] 실제 n8n Schedule Trigger 실행
- [ ] Google Drive 실제 연동
- [ ] Google Sheets 실제 연동
- [ ] Slack 실제 연동
- [ ] Streamlit UI
- [ ] 실제 T1~T8 통합 테스트
- [ ] 최종 배포 및 제출

---

## 17. 프로젝트의 핵심 가치

본 프로젝트는 단순한 AI 광고 영상 생성 도구가 아니라,
상품 선정부터 콘텐츠 기획, 사람의 승인,
영상 제작, 외부 서비스 연동 및 장애 복구까지
하나의 업무 흐름으로 연결하는 AX 시스템을 목표로 합니다.

AI의 판단 능력과 결정론적 워크플로우를 결합하여
신뢰할 수 있고 재현 가능한 업무 자동화 시스템을 구축합니다.
