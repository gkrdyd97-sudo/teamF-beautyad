# C 실제 통합 진입점 검증 — 2026-12-29

브랜치: feat/live-workflow-integration, 기준 dev bbb3f18.
이 기록은 로컬 모의/격리 DB 시험이다. 실제 서비스 E2E 성공이나 실청구 확인으로 사용하지 않는다.

## 변경 및 보존

- 새 명시적 통합 factory(8020), 네트워크 없는 설정 점검, 기존 Workflow에 A/B 서비스 주입.
- 단일 전송 worker와 중복 방지 티켓, 기존 Mock 동기 응답 유지, 실행 중 조회 경합 차단.
- UI의 티켓 보존/조회, 실제 모드 경고, 게시 비활성화, 비용 검토 대기 영상 재생.
- 기본 음성/음악 생성 비활성, 비용 unverified 고정. 안전 검증을 풀지 않았다.
- `git diff --name-only -- app/collection app/creative app/video app/shared mocks`: 출력 없음.
- 공통 Schema/Protocol 및 A/B 담당 코드·기존 Mock 파일은 변경하지 않았다.

## 실행 결과

| 검사 | 관측 결과 |
|---|---|
| 필수 기본 명령 `uv run --locked python -m unittest discover -v` | 최초 186개 중 영상 의존성 미설치로 기존 B 시험 1 failure + 1 error, 10 skip |
| `--group video`만 지정한 Mac 시험 | 한글 폰트 미지정으로 위 두 기존 B 시험 실패. 팀원 코드 변경 없이 환경 문제로 구분 |
| Mac 영상 의존성 + `TEAMF_KOREAN_FONT=/System/Library/Fonts/AppleSDGothicNeo.ttc` | 당시 전체 186개 중 184 pass, PostgreSQL DSN 미설정 2 skip |
| 초기 신규 시험 | Mac /var와 /private/var 경로의 동일성 비교 실패 → fixture 기대 경로 resolve 처리 |
| 추가 통합 비용 시험 | fixture의 사용량 5가 Mock 승인 한도 2를 넘어 수동 전환. fixture 사용량을 1로 수정, 비용 한도 검증은 유지 |
| 격리 Linux 전체 + 임시 PostgreSQL | 188개 전부 통과, skip 없음 |
| 조회 경합 보완 후 Mac 관련 회귀 | `tests.test_c_live tests.test_c_ui tests.test_api` 17개 통과 |
| 마지막 전체 Linux 회귀 | 188개 중 186 pass, 이 재시험은 DSN 미지정이므로 PG 2 skip |
| 공백 검사 | `git diff --check` 통과 |

새 C 시험은 15개다. 티켓 동시 실행·재전송·내용 충돌·오류 보존·권한·한도·Mock 격리·모델 승인·게시 금지·
비동기 네 gate UI·비용 미확인 중단·MP4 검토·hash 변조·네트워크 없는 preflight·명시적 서비스 조립을 검사한다.
시험용 MP4 데이터는 형식/hash 검사 전용 가상 바이트이며 실제 영상 생성/품질 검증 자료가 아니다.

PostgreSQL은 beautyad-live-integration-pg-test 컨테이너(pgvector/pgvector:pg17),
DB/user beauty_c_test, 공개 포트 없음, --network none. 테스트 프로세스만 같은 네트워크 namespace를 사용했다.
임시 컨테이너는 확인 후 stop/자동 제거했다. 실제 계정·운영 DB·실제 사용자 데이터는 사용하지 않았다.
Streamlit의 missing ScriptRunContext 경고는 있었지만 해당 시험은 통과했다.

## 남은 검증

- 실제 계정의 수집 자료/LLM/Higgsfield 호출, 실제 MP4와 최종 품질 및 실제 청구.
- 작업별 비용 귀속 증거와 검토 후 HITL4로 안전하게 재개하는 계약/구현.
- 실제 Drive/Sheets/Slack 쓰기·재조회·보상 및 n8n 예약 실행.
- Windows 실제 실행, 다중 프로세스/분산 worker, 재시작 시 B 후처리 메모리 복원.
- Dockerfile의 실제 영상 의존성·모델 자산·출력 마운트. 기존 Docker 기본 동작은 Mock이다.

실행 방법과 제한은 docs/live-integration.md. 이번 작업에서 실제 외부 호출/영상 크레딧 사용은 하지 않았다.
