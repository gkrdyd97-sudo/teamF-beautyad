# TeamF Beauty AX v0.3 개발 에이전트 지침

## 업무 계약
- docs/problem.md, architecture.md, contracts.md와 shared/schemas.py, interfaces.py를 먼저 읽는다.
- A: app/collection만, B: app/creative 및 app/video만 수정한다. 각 담당자는 자기 tests 하위 파일과 자기 문서를 추가해도 된다.
- C: app/shared, app/database, app/orchestration, app/api, app/integrations, n8n, db, Docker, CI 통합. 공통 계약 변경은 팀이 먼저 합의한다.
- Mock 파일을 덮어쓰지 않는다. 실제 구현은 service.py에 추가하고 기본 API는 Mock 전용을 유지한다.
- 상품 수집 단계는 상품 메타데이터만 반환한다. HITL1 이후에만 상세 분석한다.
- 데이터를 승인하는 것은 사람과 C의 서버 검증이며 LLM이나 A/B 코드가 임의 승인하지 않는다.
- HITL3 승인 전 Higgsfield 제출 금지. HITL4 승인 전 Drive/Sheets/Slack 변경 금지. 영상 수정은 프롬프트 → HITL3 재승인.
- 데이터·이미지 출처/사용권, API 정책, 비용 한도 확인. 실제 테스트 계정·비용·외부 쓰기는 별도 승인 후에만 한다.
- API Key, 토큰, 개인/운영 데이터, 영상 파일, .env, DB를 커밋하지 않는다.
- 테스트 결과를 조작하지 않는다. uv run --locked python -m unittest discover -v를 실행하고 실패/미실행 사항을 보고한다.
- 외부 API/공식 SDK가 바뀔 수 있으므로 선택한 버전의 공식 문서 검증. 타임아웃 이후 무조건 쓰기 재전송 금지.
- 기존 Mock 그래프를 대체하는 두 번째 오케스트레이션을 만들지 않는다.
