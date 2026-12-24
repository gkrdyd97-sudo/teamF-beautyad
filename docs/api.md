# Mock API 계약
POST /jobs (인증): request_id, source(oliveyoung/coupang), source_url(기본 mock URL), limit(1~100), mode=mock, fault(테스트용).
GET /jobs/{job_id}: 현재 상태와 payload, review, next_nodes.
GET /jobs/{job_id}/review: 활성 검토 target 및 hash.
POST /jobs/{job_id}/review: 승인 토큰만 가능. Body 예시는 다음 참고.
GET /jobs/{job_id}/result: 최종 결과(미완료 404).
GET /jobs/{job_id}/events: 감사 이벤트 및 operation 기록.
GET /health: 로컬 상태 확인.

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
