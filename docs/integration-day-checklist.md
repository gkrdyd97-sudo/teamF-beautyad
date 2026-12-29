# 내일 통합 준비와 실제 증빙 체크리스트

기준: 2026-12-29, teamF-beautyad, C feat/orchestration-integration.
이 문서는 계획이며 실제 연동 성공 기록이 아니다. 외부 계정·비용·쓰기 승인은 별도로 필요하다.

## 오늘 독립적으로 실행 가능한 것

```bash
cd /Users/hakyongjung/Documents/teamF-beautyad
uv run --locked python -m unittest discover -v
uv run --locked python -m scripts.c_rehearsal
git diff --check
```

리허설은 기존 Workflow와 FastAPI TestClient에 가상 자료만 전달한다.
DB는 메모리 전용이며 .env나 운영 DB, 실제 서비스 클래스는 사용하지 않는다.
네 단계 승인은 가상 데이터에 대해서만 자동 수행한다. 실제 사람 승인 증거가 아니다.
T1~T8과 T5 두 하위 시험, T6 두 장애 경로를 총 10개로 기록한다.
기본 결과는 git에서 제외된 artifacts/rehearsal/<새 실행 ID>/에 results.json과 summary.md로 저장한다.
같은 경로에 덮어쓰지 않으며 실패 결과도 FAIL로 남기고 프로세스 종료 코드는 1이다.
결과의 real_api_verified는 항상 false다. 실제 제출 시험을 완료했다고 표시하지 않는다.

## 현재 확인한 팀원 코드

- origin/dev: 521474a. 현재 브랜치의 A/B service.py는 NotImplementedError 상태다.
- origin/feat/creative-video: ceee8ad. fetch 후 소스만 확인했으며 병합·실행하지 않았다.
- 원격 A 브랜치는 이번 fetch에서 확인되지 않았다. 로컬 미공유 작업 여부는 A에게 확인한다.
- 공통 Schema/interfaces/contracts와 A/B 담당 파일 및 기존 Mock은 C가 임의 변경하지 않는다.

## B와 반드시 맞출 연결 문제

| 항목 | 읽은 코드와 연결 조건 | 합의/수정 책임 |
|---|---|---|
| 조회의 쓰기 부작용 | B chain=True에서 get_video_status가 후반 영상 생성 및 이미지 업로드를 수행한다. 공통 계약은 조회 전용이다. | B와 C가 합의. 조회를 단순 조회로 만드는 설계 또는 명시적 계약 변경 전에는 연결 금지 |
| 공급자 ID | B는 chain 조회 중 id1을 id1+id2로 변경한다. C는 동일 요청의 공급자 ID 변경을 거부한다. | 작업 ID/하위 작업 장부와 응답 계약 합의. C 검증을 단순 해제하지 않음 |
| 생성 상태 보존 | B의 _submitted/_estimated/_chained는 메모리다. 서버 재시작 후 같은 영상 작업 조회·연결이 보존되는지 미검증 | B 상태 지속성 확인, 불명확할 때 재제출 금지 |
| 크레딧 | B used_credits는 예상값이라는 주석이 있다. C integration은 provider_verified가 아니면 수동 확인 | 실제 사용량 근거와 비용 정책 합의. 추정치를 실제로 표시하지 않음 |
| 시간 | B 코드 주석은 긴 생성 대기와 내부 polling을 요구한다. C 기본 최대 조회 3회 및 deadline과 불일치 가능 | 두 계층의 최대 대기·HTTP timeout·동기 API/UI 시간 합의. 3회 2초로 충분하다고 가정 금지 |
| 이미지 | B 기본 시작 이미지 검증은 고정 모델 원본과 크기, 업로드 ID/주소 조건을 검사한다 | A/B가 HITL2 후보의 model:teamf와 상품 이미지·packshot·element 구분, 근거·사용권 준비 |
| 파일 | B 기본 임시 폴더와 C VIDEO_ARTIFACT_ROOT는 다를 수 있다 | 같은 허용 폴더를 명시적으로 지정. 컨테이너라면 동일 마운트 확인 |
| 음성/음악·후처리 | B 기본값에는 별도 생성과 로컬 도구 의존성이 있다 | 추가 호출·사용권·비용을 별도 확인. 이 준비 작업에서는 실행하지 않음 |

임시로 chain=False 같은 옵션을 사용할지 여부도 B와 합의해야 한다.
기능을 끄는 것만으로 실제 통합 검증을 완료했다고 간주하지 않는다.
이번에는 위 문제를 팀원 코드나 공통 계약을 변경해서 해결하지 않았다.

## 아침 30분 인계

A에게 받을 것: 브랜치/커밋, 실행 방법, 환경변수 이름, 실제 Product 목록과 Candidate JSON,
실패/빈 결과 구분, 이미지 출처/사용권. 실제 키는 문서·채팅에 넣지 않는다.

B에게 받을 것: 브랜치/커밋, 생성자 인자, AdScript/VideoResult JSON,
위 연결 문제 결정, 실제 MP4/QA 파일 위치, 실제/추정 크레딧 구분, 최대 대기.

C: 기존 변경 보존 → C PR 검토/머지 → 팀원 dev 반영 → A/B PR 순차 검토/통합 → 회귀 테스트.
기본 API는 Mock 전용이다. A/B 객체를 조립하는 것과 API/UI에 통합 실행 경로를 연결하는 것은 별도 작업이다.
실제 서비스 자동 로딩이나 Mock 이름으로 live 실행은 하지 않는다.

## 실제 계정 준비 (별도 승인 후)

- Drive: C 전용 테스트 폴더와 파일 생성·조회·trash 권한.
- Sheets: 전용 Results 탭 A:D = operation_id / job_id / product_id / drive_file_id.
  현재 1000행 미만, 처리 중 수동 행 삽입·정렬 금지.
- Google: 접근 가능한 단기 토큰/공급자. GOOGLE_CREDENTIALS_PATH만으로 자동 인증되지 않는다.
- Slack: 테스트 채널, 발송 및 해당 채널 이력 조회 권한. 현재 최대 500메시지 대조.
- n8n: trigger 토큰만 제공, approver 토큰 제공 금지. 실제 예약 실행 1회와 작업 ID 연결.
- Higgsfield/LLM: 승인된 예산, 실제 계정, 이미지 사용권, 비용 발생 전 HITL3.

## 실제 T1~T8 판정표

| ID | 사전 예상 | 확보할 실제 결과/증거 | 현재 실제 판정 |
|---|---|---|---|
| T1 | SUCCEEDED | 실제 트리거·LLM 출력·승인 기록·Drive/Sheets/Slack 원본 식별자와 재조회 | 미검증 |
| T2 | REJECTED | HITL1 초기 거절, 실제 테스트 환경에서 외부 변경 없음 대조 | 미검증 |
| T3 | FAILED 또는 정의한 안전 상태 | 입력/LLM 오류 주입과 쓰기 미수행 | 미검증 |
| T4 | T1과 동일 결과 | 같은 이벤트, 같은 job_id, 객체/알림 증가 없음 | 미검증 |
| T5-a | 원 승인 결과 재사용 | 같은 결정 재전송, 외부 객체 증가 없음 | 미검증 |
| T5-b | 401/403 또는 입력 거절 | 무권한 승인·위조 actor 거부, 변경 없음 | 미검증 |
| T6 | 조회 복구 또는 MANUAL_REQUIRED | 주입 위치, 불명확 결과 재조회, 무조건 재전송 없음 | 미검증 |
| T7 | COMPENSATED | 실제 Drive 생성 뒤 Sheets 실패 주입, 실제 Drive 보상과 재조회 | 미검증 |
| T8 | MANUAL_REQUIRED | 보상 실패 주입, 잔여 객체 ID/담당자/수동 복구 절차 | 미검증 |

T1/T2/T4/T5와 T7의 최초 변경·보상은 실제 테스트 서비스 증거가 필요하다.
T3, T6, T7 후속 실패, T8 실패는 주입 가능하되 실제 호출 범위를 적는다.
각 실행은 예상 상태를 먼저 정하고, 시각·job/thread ID·요청 ID·외부 ID·전후 재조회·승인 기록을 연결한다.
인증 헤더와 키는 제거한다. 실패 원본은 보존하고 재시험은 새 기록으로 남긴다.
HITL4 거절에는 이미 발생한 제작 비용이 있으므로 T2 무변경 거절 증빙으로 대신하지 않는다.

## 오후 마감

1. 실제 전체 경로 1건 완료와 보상 결과를 확보한다. 완료 전 성공 수치를 만들지 않는다.
2. 정상 성공률은 실제 정상 성공/시도, 시험 통과율은 예상과 외부 결과를 충족한 시험/전체 시험으로 구분한다.
3. 다른 팀원이 README대로 재실행하고 contributions/report/PR 리뷰 근거를 정리한다.
4. 실제 시연·백업 녹화는 토큰을 가린다. 사전 생성 영상은 생성 시점을 밝힌다.
5. PDF 현황을 실제 결과로 갱신하고 제출 버전/태그를 팀 승인 후 고정한다.

## 팀원에게 전달할 메시지

> C 승인·DB·복구 흐름과 Mock 리허설 도구를 준비했습니다. 아침에 브랜치와 실제 입력·출력 샘플부터 함께 확인하고 PR을 순차 통합하려고 합니다. A는 상품 목록/Candidate, B는 AdScript/영상 결과와 실행 방법을 준비해주세요. 특히 B chain 조회의 추가 생성·작업 ID 변경·크레딧 추정·이미지 조건은 C 계약과 먼저 맞춰야 합니다. 키는 깃이나 채팅에 공유하지 않고 각자 로컬에 설정해주세요.
