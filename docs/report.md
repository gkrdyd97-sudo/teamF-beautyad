# v0.3 기반 검증 보고서
## 실제 수행 범위
로컬 Python + SQLite + LangGraph 테스트 26개 실행 및 통과. sheets_fail → COMPENSATED, compensation_fail → MANUAL_REQUIRED CLI 데모도 확인. 테스트 로그는 evidence/mock-test-results.txt.
모든 외부 서비스, 상품 수집, LLM 결과는 Mock임. 실제 비용이나 외부 변경 없음.
## 아직 검증하지 않은 항목
- 랭킹 출처/API 접근 및 이미지 권리
- 실제 광고 생성 LLM, Higgsfield 및 제한된 크레딧 시험
- 실제 Drive, Sheets, Slack 요청/응답·업무 결과 재조회
- 실제 n8n 스케줄 실행
- Postgres 업무 Adapter 및 PostgresSaver 전환
- 다중 작업자 환경, 중간 장애 후 승인 DB/checkpoint 자동 대조
- 실제 T1~T8, 자동화 시간·비용 성과 측정, 다른 팀원의 재현 시험 및 제출 태그
## 성공 판정
Mock 테스트 성공은 개발 기반 검증이며 발제의 실제 외부 도구 연동 성공과 동일하지 않다.
