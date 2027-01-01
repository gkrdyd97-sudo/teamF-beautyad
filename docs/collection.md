# A 상품 수집·분석 (feat/collection-analysis)

## 올리브영 접속 정책 (2026-12-29 확인)

- **접속**: 팀원이 연 `robots.txt`의 Claude 항목은 `/store/main/getBestList.do`와 `/store/goods`를 허용한다.
  다른 프로그램에도 허용되는지는 확인하지 않았으므로 랭킹 페이지는 **Claude가 브라우저로** 연다. Python 코드는 접속하지 않는다.
- **이용**: 이용약관 v5.0(2026-12-21 시행) 제17조 ①항 3호와 제29조 ②항은 서비스에서 얻은 정보를 회사의
  **사전 승낙 없이 상업적·영리 목적으로 이용하는 것을 금지**한다. 실제 광고 제작에 쓰기 전에 승낙을 받아야 한다.
- 로그인 요구, 보안문자, 차단 화면이 나오면 우회하지 않고 실패로 끝낸다.

| 단계 | 방법 |
|---|---|
| 랭킹 목록 | Claude가 브라우저로 랭킹 페이지를 저장 → `import --file`이 `ranking.csv` 저장 |
| 상세 정보·이미지 | Claude가 상품 페이지의 사진을 `<상품 ID>/images/`에 저장하고 `product.json`을 채움. 사람이 직접 채워도 됨 (`docs/shorts-template.pdf`의 A 항목) |

## 사용 순서

Claude가 `https://www.oliveyoung.co.kr/store/main/getBestList.do`를 열고 `download` 명령으로
`data/collection/oliveyoung/page.html`에 저장한 뒤 실행한다.

```powershell
uv run --locked python -m app.collection.worksheet import --file data/collection/oliveyoung/page.html
uv run --locked python -m app.collection.worksheet new <상품 주소>    # 상품 시트 만들기
uv run --locked python -m app.collection.worksheet check <상품 ID>   # 빠진 항목 확인, AI 호출 없음
```

파일이 저장된 시각을 수집 시각으로 쓴다. 1위부터의 순위를 읽지 못하면 실패하고 기존 `ranking.csv`는 그대로 둔다.
`--file`이 없으면 사람이 브라우저에서 복사한 목록을 클립보드에서 읽는다. 매일 자동 실행은 아직 등록하지 않았다.

1. 작업을 시작해 HITL 1 목록에서 상품을 고른다. **아직 승인하지 않는다.**
2. 그 상품의 시트를 채우고 `check`로 확인한다.
3. HITL 1을 승인한다. 승인 즉시 분석이 실행된다. 이때 시트가 없으면 작업이 `FAILED`로 끝나고,
   누적 DB 중복 제거 때문에 같은 상품이 다음 작업의 후보로 나오지 않는다.
4. HITL 2에서 `reanalyze`를 보내면 시트를 다시 읽는다. 시트를 고친 뒤 보내면 된다.

파일은 `data/collection/oliveyoung/`에 있고 git에서 제외된다. 상품별 폴더 이름은 상품 ID다.

## 화면으로 하기

터미널 두 개에서 실행한다. 첫 줄은 `.env`가 없거나 토큰을 아직 만들지 않았을 때 한 번만 실행한다.

```powershell
uv run --locked python -X utf8 -m scripts.init_env
uv run --locked --env-file .env python -m app.collection.server
uv run --locked --env-file .env --group ui streamlit run app/collection/ui.py --server.address 127.0.0.1
```

- 랭킹 가져오기, 시트 작성, 분석 결과 확인, HITL 1·2 승인을 한 화면에서 한다. 위 명령과 같은 파일을 읽고 쓴다.
- HITL 1은 `1. 랭킹 목록` 탭의 표 아래에 있다. `작업 시작`을 누르고 표에서 상품을 고른 뒤 `상품 승인`을 누른다.
  HITL 2는 `4. 특징·이미지 승인` 탭에 있다.
- 승인 버튼은 C의 API에 요청만 보낸다. 서버가 검증하고 기록한다. 승인자 이름은 `.env`의 `LOCAL_APPROVER_ID`다.
- 시트가 분석을 통과하지 못하면 HITL 1 승인 버튼이 눌리지 않는다.
- 이 서버는 수집·분석만 실제이고 대본·영상·저장은 Mock이다. HITL 3부터는 이 화면에서 다루지 않는다.
- OpenAI는 `상세페이지_원문`이 있을 때 AI 포함 분석, 상품 승인, 재분석 버튼을 누르면 호출한다.
- 작업 기록은 시트 폴더의 `workflow.db`, `checkpoints.db`에 남는다. 서버는 8010번 포트를 쓴다.
- 이미지는 상품 폴더에 저장된 파일만 보여 준다. 화면에 로그인이 없으므로 내 컴퓨터에서만 연다.

## 환경변수
| 이름 | 용도 |
|---|---|
| `OPENAI_API_KEY` | `상세페이지_원문`을 붙여 넣은 경우에만 사용(B와 같은 모델) |
| `TEAMF_COLLECTION_DIR` | 시트 폴더(기본 `data/collection/oliveyoung`) |
| `TEAMF_COMPARISON_DIR` | 광고용 비교 원본 폴더. B와 같은 값(기본 `data/comparisons`) |

`ranking.csv`의 `collected_at`이 24시간을 넘으면 예외를 낸다. 매일 13:00 실행 전에 새로 수집한다.

## PDF 항목과 출력
| PDF 항목 | 시트 위치 | 특징·이미지 ID |
|---|---|---|
| 상품명·브랜드명·용량 | `항목` | NAME, BRAND, VOLUME |
| 타깃 / 브랜드 톤·대표 색 | `항목` | TARGET / TONE, BRANDCOLOR |
| 주요 효능(중요도 순) | `효능` | EFF1(`대표 효능: …`), EFF2… |
| 효능별 근거 특징·성분 | `효능[].근거특징` | EFF1-WHY1… |
| 인증·시험 문구 원문 | `인증시험` | CERT1… |
| 기능성 인증 여부 | `기능성인증` | FUNC-미백 등. 인증이 `false`이고 원문이 있으면 FUNC-NONE |
| 제형·색·질감 / 사용법 | `항목` | FORM, TEXTURE / USAGE |
| 추천 피부 타입·고민 / 후기 사용감 | `항목` | SKIN / REVIEW |
| 상품 정면 사진 / 용기 색·모양 | `이미지` / `항목` | packshot:N / CONTAINER |
| 전후 비교·설명 이미지(4쪽) | `비교자료` | comparison:ad:… 또는 comparison:internal:… |
| 색상 옵션(다색 상품, B 규칙) | `항목` | SHADES, HEROSHADE |

PDF는 전달 형식을 `VerifiedFeature`로 적었지만, 공통 계약대로 A는 `ExtractedFeature`를 돌려준다.
승인 정보는 HITL 2 이후 C가 붙인다.

## 선택값
- 이미지 `종류`: `제품정면`이면 `packshot:`이 된다. 다른 값은 일반 사진이다.
- `사용권`: 확인 / 미확인 / 시험용. 시험용은 사용권 확인 없이 내부 시험에만 쓴다. 상품 폴더 안의 `파일`이 필요하고
  근거와 `Candidate.reason`에 "실제 광고 사용 금지"가 붙는다. 비교자료에서는 내부 검토용으로만 남는다.
- 비교자료 `유형`: 전후사진 / 설명도 / 시험그래프 / 없음. `검토결과`: 내부 참고 / 광고 검토 대상 / 제외
- 비교자료 `파일`: 상품 폴더 안의 PNG/JPEG 파일 이름. 합본은 나누지 않는다.

## 검사 규칙
- 근거 원문이 없는 효능·성분은 제외한다. 사람이 판단한 값(타깃, 톤 등)은 근거 종류를 `manual`로 구분한다.
- 미백·주름·자외선은 인증 여부와 인증 원문이 모두 있어야 넘긴다. 없으면 그 단어가 든 문구를 제외한다.
- AI는 붙여 넣은 원문을 항목별로 나누기만 한다. 원문에 글자 그대로 없는 값은 버린다. 사람이 적은 값이 우선한다.
  인증 여부와 사용권은 AI가 정하지 않는다.
- 시험용이 아닌 사진은 사용권 `확인`이고 올리브영이 아닌 https 주소여야 한다. 뒤 단계가 그 주소를 자동으로 내려받기 때문이다.
  B 영상 입력에는 Higgsfield 업로드 주소가 필요하다.
- 비교자료는 PDF 4쪽 확인 항목이 모두 있어야 광고용 ID를 받는다. 아니면 내부 검토용으로 남긴다.
- 빠진 항목과 제외 사유는 `Candidate.reason`에 적힌다. `ad_fit_score`는 준비 목록을 채운 비율이며 광고 효과 예측이 아니다.
- 근거가 있는 효능이나 사용 가능한 사진이 하나도 없으면 예외를 낸다.

## C 연결 예시
```python
from app.collection.service import BeautyCollection
from app.video.teamf import TeamFWorkflow

flow = TeamFWorkflow("beauty.db", "checkpoints.db", collection=BeautyCollection())
```
`source="oliveyoung"`, `source_url`은 위 랭킹 주소를 쓴다. 기본 API는 계속 Mock이다.

## 아직 확인하지 못한 것
- 상업적 이용 승낙. 받기 전에는 개발·시험용으로만 쓴다.
- 매일 무인 실행과 클립보드 방식의 실제 화면 복사. 저장한 페이지 방식은 실제 100개를 화면과 대조했다.
- 전체 랭킹에는 위생용품 등 뷰티가 아닌 상품도 섞여 있다. 아직 걸러내지 않는다.
- 실제 상품 시트와 실제 AI 추출 품질. 테스트는 모두 가상 상품과 가짜 응답이다.
- 상품 이미지 사용권. 판매자·브랜드에 사람이 확인해야 한다.
- 쿠팡은 지원하지 않는다(첫 MVP는 출처 1개).
