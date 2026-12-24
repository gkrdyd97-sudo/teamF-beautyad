# 12월 26~27일 주말 — 3인 독립 개발 작업 계획

## C 정학용: 금요일 이전 공동 기반 제공
- main에 스타터 v0.3 최초 업로드, 팀원 초대, README 실행 방법 공유.
- 실제 데이터 수집 출처 1개, 테스트 계정 접근, 영상 모델·비용 한도, 테스트 Drive/Sheets/Slack 확정.
- 공통 함수·Schema 변경은 PR 또는 팀 합의 후 main에 먼저 반영.

## 브랜치 전략
| 담당 | 브랜치 | 주말 완료 조건 |
|---|---|---|
| A | feat/collection-analysis | 허용된 데이터 출처 1개 랭킹 목록 반환, 선택 상품 근거·특징·이미지 Candidate 반환, 입력/출력 예시·단독 테스트 |
| B | feat/creative-video | 승인 데이터 입력으로 AdScript 반환, Higgsfield 제출/조회 기능 및 테스트, 비용·모델·요청 ID·오류 문서 |
| C | feat/orchestration-integration | Mock 구조 유지, 실제 외부 어댑터/재조회·보상, PostgreSQL 전환 또는 명시된 SQLite 운영 범위, 통합 테스트 |

## 신규 GitHub 준비
아직 원격 저장소 생성·Push는 하지 않았다. 새 **private** GitHub 빈 저장소 생성 후 ZIP 압축 해제 위치에서:
```bash
git init -b main
git add .
git diff --cached --stat
git commit -m "chore: 3인 뷰티 AX 공통 스타터 v0.3"
git remote add origin <새_GitHub_저장소_URL>
git push -u origin main
```
팀원 초대 및 브랜치 보호/PR 리뷰 권장. 기존 저장소 원격을 덮어쓰지 않는다.

각 팀원:
```bash
git clone <새_GitHub_저장소_URL>
cd <저장소_폴더>
uv sync --locked
uv run --locked python -m unittest discover -v
git switch -c feat/collection-analysis  # A 예시. B/C는 위 브랜치명 사용.
```

## 독립 개발 규칙
1. 기존 Mock은 수정하지 않는다. A/B는 담당 서비스 및 추가 단위 테스트만 작업한다.
2. 공유 스키마나 실행 규칙 변경이 필요하면 C에게 먼저 알린다.
3. 실제 계정·API 키는 팀 공용 Git에 저장하지 않는다. 별도의 테스트 계정/승인된 비용만 사용.
4. 실제 연동 함수가 실패하면 빈 결과 뒤에 성공으로 숨기지 말고 구체적인 예외/상태 반환.
5. PR 본문에 함수별 입력 예시, 출력 예시, 독립 실행 방법, 테스트 결과, 미구현 사항 포함.
6. 각자 브랜치에서 실제 연동 검증 전 Mock 통합 테스트가 통과해야 한다.

## 월요일 통합 순서
A 목록 → A 상세 분석 → HITL2 → B 대본 → HITL3 → B 영상 → HITL4 → C Drive → Sheets → Slack.
한 번에 전부 live 전환 금지. 승인 분기 및 실패 경로 확인 후 실제 테스트 서비스로 전환.
등장하는 모든 review/operation ID를 evidence에 마스킹해 기록하고 T1~T8 실제 요구사항 수행.
