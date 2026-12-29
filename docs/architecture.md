# 최종 Mermaid / 아키텍처 v0.3

아래는 최종 목표 설계이며 실서비스 분기는 구현 완료가 아니다. 실제 Mock StateGraph의 렌더링 원문은 runtime-graph.mmd 참고.

```mermaid
flowchart TD
  T([n8n 매일 13시]) --> API[FastAPI 작업 생성]
  API --> DUP{동일 이벤트?}
  DUP -->|예| E([기존 실행 반환])
  DUP -->|아니오| COLLECT[뷰티 랭킹 수집]
  COLLECT --> SCHEMA[Schema 검증과 Product ID 추출]
  SCHEMA --> DEDUP[누적 DB 중복 제거]
  DEDUP --> N{신규 상품 존재?}
  N -->|없음| NO([NO_NEW_PRODUCTS])
  N -->|있음| SAVE[신규 상품 내부 DB 저장]
  SAVE --> P[상품 후보]
  P --> H1{HITL1 상품 선택}
  H1 -->|재선택| P
  H1 -->|선택| A[선택 상품 근거·특징·이미지 분석]
  A --> H2{HITL2 특징과 이미지 선택}
  H2 -->|재분석| A
  H2 -->|상품 변경| P
  H2 -->|승인| V[Verified Features / Verified Images]
  V --> AD[AI 대본·콘티·영상 프롬프트 생성]
  AD --> VALID[Schema·승인된 특징·이미지·제작 비용 검증]
  VALID --> H3{HITL3 대본·프롬프트·비용 승인}
  H3 -->|수정| AD
  H3 -->|승인| GEN[Higgsfield 생성 요청 및 ID 기록]
  GEN --> POLL[상태 조회]
  POLL -->|진행 중 한도 내| POLL
  POLL -->|완료| TMP[임시 영상 및 크레딧 기록]
  POLL -->|확정 실패| FAIL([FAILED])
  POLL -->|결과 불명확| MAN([MANUAL_REQUIRED])
  TMP --> H4{HITL4 최종 영상·저장 승인}
  H4 -->|수정| AD
  H1 -->|거절| REJ([REJECTED])
  H2 -->|거절| REJ
  H3 -->|거절| REJ
  H4 -->|거절: 이미 발생한 비용 기록| REJ
  H4 -->|승인| DRIVE[Drive 업로드 및 재조회]
  DRIVE -->|검증 성공| SHEETS[Sheets 결과 기록 및 재조회]
  SHEETS -->|검증 성공| SLACK[Slack 테스트 채널 통지 및 확인]
  SLACK -->|성공| SUCCESS([SUCCEEDED])
  DRIVE -->|실패 또는 불명확| REC[외부 결과 재확인]
  SHEETS -->|실패 또는 불명확| REC
  SLACK -->|실패 또는 불명확| REC
  REC --> R{안전한 대응?}
  R -->|전체 결과 확인| SUCCESS
  R -->|안전하게 재개 가능| NEXT[미완료 단계만 재개]
  NEXT --> DRIVE
  NEXT --> SHEETS
  NEXT --> SLACK
  R -->|보상 가능| COMP[Sheets 기록 복구·Drive 생성 파일 정리]
  R -->|변경 없음| FAIL
  R -->|불명확 또는 복구 불가| MAN
  COMP --> CHECK{보상 결과 재조회}
  CHECK -->|성공| DONE([COMPENSATED])
  CHECK -->|실패| MAN
  SCHEMA -. 오류 .-> FAIL
  A -. 검증 오류 .-> FAIL
  VALID -. 검증 오류 .-> FAIL
```

## 책임 경계
- A는 collection: 목록, 선택된 상품 상세 분석.
- B는 creative + video: 승인된 자료를 받는 대본, 프롬프트, 생성 요청/상태.
- C는 application: FastAPI, 업무 DB, LangGraph, HITL, 외부 쓰기, 복구. n8n은 트리거/연동 경계. 그래프와 중복 오케스트레이션 금지.

## ID와 상태
job_id = thread_id. request_id는 Trigger 및 승인 요청마다 고유하며 같은 논리 요청에서는 재사용. review_id 및 target_hash는 검토 버전 고정. operation_id는 job_id + 작업 종류 + 버전. DB는 업무 기록·누적 상품·외부 작업 장부·승인, Checkpointer는 실행 State/다음 Node.
기본 Mock은 SQLite 파일 2개를 활용한다. C 통합 브랜치는 PostgreSQL 업무 저장소 및 공식 PostgresSaver도 선택 지원한다.
SQLite 파일 잠금 또는 PostgreSQL advisory lock으로 실행을 직렬화한다. 비정상 종료 후 원장과 checkpoint를
대조하는 /reconcile은 이미 반영된 결정 또는 원래 승인 gate에서만 복구한다. 불명확한 중간 노드는 수동 확인한다.
실행 방법과 현재 한계는 c-integration.md를 참고한다.
