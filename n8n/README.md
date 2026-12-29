# WF01 — n8n Schedule Trigger (가져오기용 템플릿)

1. .env 설정 및 Docker Compose 실행 (이 환경에서는 Docker 실행 검증하지 못함).
2. http://127.0.0.1:5678에서 로컬 n8n 초기 관리자 설정.
3. schedule-mock.json Import. 활성화는 기본 비활성.
4. HTTP Header Auth Credential 생성: Name Authorization, Value Bearer [LOCAL_TRIGGER_TOKEN 실제 값]. 승인 토큰은 n8n에 제공하지 않는다.
5. Create job (mock) 노드에서 이 Credential 선택.
6. Docker Compose 내부 API URL은 http://api:8000/jobs. 다른 실행 환경이면 URL 변경.
7. Workflow timezone Asia/Seoul 확인. Schedule expression 0 13 * * *.
8. 출처를 실제 선택한 한 곳에 맞춰 source 및 request_id prefix를 함께 변경한다. 현재 템플릿은 oliveyoung Mock 예시.
9. 동일 날짜 13시 이벤트에서 동일 request_id를 사용하므로 중복 실행을 막는다.
10. Manual 실행은 템플릿 검증용. 발제의 실제 Schedule Trigger 검증은 활성화한 후 실제 스케줄 실행 이력을 별도로 확보.
11. 승인 및 이후 실행은 LangGraph가 통제한다. n8n에서 전체 승인 로직을 복제하지 않는다.

2026-12-29 C 검증: 격리된 n8n 3.5.8 컨테이너에서 비활성 workflow 1개 import 성공.
이미지 digest: sha256:ff6579e7045a8916ea101cc11081ed7a3593d5cab61ad31d07fa48d2e1155f9b.
실제 13:00 스케줄 실행·Credential 연결·외부 변경은 검증하지 않았다. 운영 버전 고정은 팀 합의 후 한다.
