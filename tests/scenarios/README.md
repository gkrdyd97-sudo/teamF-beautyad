# 발제 T1~T8 사전 계획 및 현재 검증 범위
아래 테스트는 모두 Mock 선검증. 실제 계정 테스트 시 동일 Job ID 또는 대응 실행 ID와 before/after 조회 증거를 별도 저장.

| ID | 사전 계획 | Mock 증거 | 발제 실제 검증 |
|---|---|---|---|
| T1 | 실제 스케줄 → HITL 1~4 → 실제 Drive/Sheets/Slack → 재조회 SUCCEEDED | test_t1_four_interrupts_only_selected_and_no_premature_writes | 미실행 |
| T2 | HITL1 거절, 생성/업로드/기록/알림 미실행 | test_t2_early_reject, test_t2_late_reject_records_credits | 미실행 |
| T3 | 잘못된 입력/LLM 출력 차단 및 제한 재시도·종료 | test_t3_bad_analysis, test_t3_invalid_image_does_not_consume_review | 실제 LLM 미실행, Mock 검증 실패는 즉시 안전 종료 |
| T4 | 동일 이벤트 재수신, 중복 외부 객체 없음 | test_t4_dedup_request_and_cumulative_product_db | 미실행 |
| T5-A | 동일 승인 재전송 | test_t5_same_approval_replay, test_t5_concurrent_same_approval | 실제 서비스 미실행 |
| T5-B | 미인가 승인 차단 | test_http_auth_live_block_and_t5_unauthorized | 실제 서비스 미실행 |
| T6 | 외부 Timeout/오류, 재조회 또는 안전 정지 | test_t6_video_timeout_fail_closed, test_t6_drive_timeout_requery | 실제 API 또는 통제된 장애 통합 검증 미실행 |
| T7 | 실제 Drive 업로드 후 Sheets 실패 주입, 실제 Drive 정리 및 재조회 | test_t7_partial_mock_compensation | 최초 외부 변경 및 보상 실제 수행 필요 |
| T8 | 보상 실패 및 잔여 변경, 수동 복구 | test_t8_compensation_failure | 통제된 실제 통합 시험 미실행 |

회귀 시험은 기존 기록을 덮어쓰지 말고 새 evidence 파일 및 실행 시각으로 기록.
