# Runbook (Mock 기준 / 실제 서비스 확장 필수)

## 정상 중단·재시작
승인 대기 Job ID를 저장한다. 같은 WORKFLOW_DB_PATH와 CHECKPOINT_DB_PATH로 서버를 재시작한다. GET /jobs/{id}에서 활성 review 확인 후 해당 ID/hash로 승인.
업무 DB와 checkpointer 중 하나만 제거/초기화하지 않는다. 자동 재개되지 않는 실행을 임의 승인 처리하지 않는다.

## MANUAL_REQUIRED
GET /jobs/{id} 및 /events로 현재 상태와 operation ID, 오류 원인 확인.
- video_submission_uncertain: 외부 요청이 접수되었을 수 있다. 원래 요청의 provider ID 등 확인 전 재생성 금지.
- slack_outcome_unknown: 결과 기록과 Drive를 유지하고 메시지 발송 여부 조회. 확인 없이 중복 알림/삭제 금지.
- checkpoint_or_approval_reconciliation_required: 승인 원장에 pending 결정이 있고 checkpoint와 원자적 저장이 불가능한 경우. DB와 그래프 위치 대조 전 자동 재개 차단.
- drive_compensation_failed: 그 작업의 생성 파일만 확인·정리. 다른 작업의 파일을 삭제하지 않는다.
- 실제 사용한 크레딧은 영상 수정/거절/보상 후에도 기록한다. 환급 가정 금지.

수동 처리 시 담당자, 실행 ID, 실제 변경 전후 결과 및 복구 시각 기록. 현재 Mock에서 외부 잔여 객체는 mock_objects 테이블에 있음. 자동 복구 정책을 수정하거나 DB 상태를 직접 변경해 성공으로 위장하지 않는다.
