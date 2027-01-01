# 전체 업무 화면 (ui/teamf_app.py)

상품 수집부터 HITL 1~4 승인, 결과와 로그까지 한 화면에서 한다. 새 그래프나 새 서버는 없다.
작업과 승인은 C의 API에 요청만 보내고, 검증·기록·다음 단계 실행은 서버가 한다.

## 실행

첫 줄은 `.env`가 없거나 토큰을 아직 만들지 않았을 때 한 번만 실행한다. 나머지는 터미널을 하나씩 쓴다.

```powershell
uv run --locked python -X utf8 -m scripts.init_env
uv run --locked --env-file .env python -m app.collection.server   # 실제 수집·분석, 8010
uv run --locked --env-file .env python -m app.api                 # 전체 Mock, 8000 (시연할 때만)
uv run --locked --env-file .env --group ui streamlit run ui/teamf_app.py --server.address 127.0.0.1
```

화면에 로그인이 없고 `.env`의 승인 토큰을 쓰므로 내 컴퓨터에서만 연다.

## 메뉴

| 메뉴 | 하는 일 |
|---|---|
| 작업 현황 | 승인 대기 작업, 전체 상태, 사용 크레딧 |
| 상품 수집·분석 | A의 화면 그대로: 랭킹, 상품 시트, 분석 결과 ([collection.md](collection.md)) |
| 승인·제작 | 작업 시작, HITL 1~4 승인·수정·취소, 최종 결과 |
| 실행 로그·오류 | 외부 작업, 실행 기록, 승인 원장 안전 대조 |

## 연결 서버

| 선택 | 주소 (환경변수) | 실제로 동작하는 단계 |
|---|---|---|
| 실제 수집·분석 | 8010 (`TEAMF_COLLECTION_API_URL`) | 수집·분석만. 대본·영상·저장은 Mock |
| 전체 Mock | 8000 (`API_BASE_URL`) | 없음. 장애 시험을 고를 수 있다 |

실제 대본·Higgsfield 영상·Drive/Sheets/Slack을 켜는 서버는 아직 없다. 계정·비용·외부 쓰기 승인을 받은 뒤
C가 `assemble(...)`로 만든 Workflow를 `create_app`에 넣어 띄우고, 위 환경변수에 그 주소를 적으면 된다.
이 화면은 서버의 `mode`가 `mock`이 아니면 HITL 3에 비용 경고를 보여 준다. 실제 연결로는 아직 시험하지 않았다.

## 승인 규칙

- HITL 3과 4는 확인란에 표시해야 승인할 수 있다. 영상을 불러오지 못하면 HITL 4를 승인할 수 없다.
- 수정 한도에 도달하면 수정 버튼을 막는다. 한도를 넘겨 보내면 작업이 수동 확인 상태로 끝나기 때문이다.
- 같은 버튼을 다시 눌러도 같은 요청 ID를 보내므로 두 번 처리되지 않는다.

`ui/orchestration_app.py`는 C의 개발용 화면이고 Docker의 `ui` 서비스가 사용한다. 이 화면으로 바꿀지는 팀이 정한다.
