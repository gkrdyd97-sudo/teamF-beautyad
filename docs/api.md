# Mock API 계약
POST /jobs (인증): request_id, source(oliveyoung/coupang), source_url(기본 mock URL), limit(1~100), mode=mock, fault(테스트용).
GET /jobs/{job_id}: 현재 상태와 payload, review, next_nodes.
GET /jobs/{job_id}/review: 활성 검토 target 및 hash.
POST /jobs/{job_id}/review: 승인 토큰만 가능. Body 예시는 다음 참고.
GET /jobs/{job_id}/result: 최종 결과(미완료 404).
GET /jobs/{job_id}/events: 감사 이벤트 및 operation 기록.
GET /health: 로컬 상태 확인.

## C 통합 추가
- GET /jobs?limit=100: 최대 100개 작업 상태 목록. 인증 필수.
- POST /jobs/{job_id}/cancel: approver 토큰, {request_id, reason}. 승인 gate에서만 취소. 같은 요청 재전송 가능.
- POST /jobs/{job_id}/reconcile: approver 토큰. pending 승인 원장과 checkpoint가 일치할 때만 안전 대조.
  중간 서비스 실행을 무조건 재시도하는 API가 아니다. 근거 불충분하면 MANUAL_REQUIRED 유지.
- GET /jobs/{job_id}/review/video: 승인 대기 대상 hash와 일치하는 허용 디렉터리의 로컬 MP4.
  Mock 파일/임의 URL/허용 경로 밖 파일은 404, 변경된 파일은 409.
- GET /jobs/{job_id}/review/quality: 검증된 영상 옆 .qa.json. 없으면 404.
- GET /docs, /openapi.json, /redoc은 문서 조회용으로 공개. 실제 업무 API는 계속 인증 필수.
  Swagger Authorize에 Bearer 토큰을 입력한다. 생성은 trigger/approver, 승인·취소·복구는 approver만 허용한다.

기본 API가 Mock 전용인 점은 유지한다. PostgreSQL backend 선택도 실제 A/B·외부 서비스 활성화를 뜻하지 않는다.
현재 202는 동기적으로 해당 구간까지 실행한 응답이며 background worker 접수를 의미하지 않는다.

## HITL1 요청 예시
```json
{
  "request_id": "approve-product-001",
  "review_id": "GET review의 실제 review_id 사용",
  "stage": "product",
  "target_hash": "GET review의 실제 target_hash 사용",
  "action": "approve",
  "product_id": "MOCK-P001"
}
```
HITL2: stage=analysis, product_id, feature_ids=["F001"], image_ids=["IMG001"].
HITL3/HITL4: stage=script/video, action=approve. 선택 ID 없음.
새 검토에 새 request_id 사용. 재전송은 기존 body와 request_id를 동일하게 유지.
revise/reanalyze는 feedback 필수. cancel 액션에 상품·특징·이미지 선택값 포함 금지.

```bash
curl -s http://127.0.0.1:8000/jobs/$JOB_ID/review -H "Authorization: Bearer $LOCAL_APPROVER_TOKEN"
curl -s -X POST http://127.0.0.1:8000/jobs/$JOB_ID/review \
  -H "Authorization: Bearer $LOCAL_APPROVER_TOKEN" \
  -H "Content-Type: application/json" --data-binary @review.json
```

401 미인증, 403 승인 권한 없음, 404 리소스 없음, 409 중복 내용 변경/만료 검토, 422 입력 형식 불량.
202는 접수·해당 구간 실행 응답이며 현재 Mock API에서 별도의 비동기 워커를 의미하지 않는다.
