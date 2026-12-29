# B 광고 기획·영상 제작 (feat/creative-video)

## 구현 범위
| 파일 | 내용 |
|---|---|
| `app/creative/service.py` | `BeautyCreative.generate_script`: 승인 특징·이미지 → LLM → 검증 → `AdScript` |
| `app/video/service.py` | `HiggsfieldVideo.submit_video` / `get_video_status`: Higgsfield MCP로 제출·조회, 완료 영상 임시 저장·해시 |
| `tests/test_creative_service.py`, `tests/test_video_service.py` | 외부 호출 없는 단위 테스트 (가짜 LLM, `httpx.MockTransport`) |

Mock(`mock.py`)과 공통 계약은 바꾸지 않았다.

## 전체 업무 흐름 3·4단계와의 대응

**3단계 AI 광고 기획** (HITL 2 승인 → HITL 3)

| 흐름 단계 | 담당 | 구현 |
|---|---|---|
| Verified Features·Images 확정 | C | `verify_analysis_selection` (공통) |
| AI 광고 기획 및 영상 프롬프트 생성 | B | `generate_script` |
| Schema 및 승인 특징·이미지 검증 | B·C | B: `validate_plan` / C: `validate_script_features`·`validate_script_images` |
| 제작 조건 및 예상 비용 확인 | B | `check_production`(모델·길이·비율), `estimated_credits` ≤ `credit_limit` — LLM 호출 전에 검사 |
| HITL 3 수정 | C → B | `feedback`, `previous`를 넣어 `generate_script` 재호출 |

**4단계 AI 광고 영상 제작** (HITL 3 승인 → HITL 4)

| 흐름 단계 | 담당 | 구현 |
|---|---|---|
| Higgsfield 영상 생성 요청 | B | `submit_video` (제출 직전 `check_production` 재확인) |
| 영상 요청 ID 저장 | C | `provider_task_id`를 operation 장부에 기록 |
| 생성 상태 조회 | B | `get_video_status` (조회 전용) |
| 진행 중·한도 내 → 대기 후 재조회 | C | `PROCESSING`, 조회 횟수 한도는 C 그래프 |
| 결과 불명확 → MANUAL_REQUIRED | B → C | `UNKNOWN` + `error_code` (`SUBMISSION_UNKNOWN`, `STATUS_UNAVAILABLE` 등) |
| 확정 실패 → 실패 원인·사용 비용 기록 → FAILED | B → C | `FAILED` + `error_code`. 환급을 가정하지 않으므로 `used_credits`는 `None`(모름) |
| 완료 → 임시 영상·크레딧 기록 | B → C | `COMPLETED` + `artifact_ref`·`video_sha256`·`used_credits`(예상값, `measure_credits=True`면 거래 내역 실제값) |
| HITL 4 수정 → 기존 비용 기록 → 3단계 → HITL 3 재승인 | C → B | 새 `version`으로 `generate_script`, 새 `video_version`으로 `submit_video` |
| HITL 4 거절 → 임시 결과 정리·비용 기록 | C → B | `discard_artifact(artifact_ref)`: B 임시 폴더 안 파일만 삭제. 비용 기록은 유지 |

## 대본 생성 (`generate_script`)
- 입력: `Product`, `VerifiedFeature` 목록, `VerifiedImage` 목록, `version`, `feedback`, `previous`.
- LLM에는 승인 특징의 `feature_id`·`claim`만 보낸다. LLM은 주입 가능(`llm=`), 기본은 OpenAI Responses API(`OPENAI_API_KEY`).
- 기본값: Kling 4.0(`kling4_0`), 20초, 5컷, 9:16.
- 코드 검사(실패 시 오류 내용을 붙여 1회 재요청, 그래도 실패면 `ValueError`):
  - `used_feature_ids` ⊆ 승인 특징, 대표 효능 포함
  - 컷 수, 컷 길이(기본 3초 이상, 효능 설명형은 아래 고정 시간), 길이 합계
  - 금지 표현(의약품 오인·효과 보장·경험담·전후 비교), 미백·주름·자외선은 승인 특징에 근거가 있을 때만
  - 영상 프롬프트는 영어(한글이 있으면 화면에 글자가 생길 수 있음)
- 출력: 컷별 프롬프트는 `scenes[].video_prompt`, 전체 프롬프트는 시간 순서로 합친 `video_prompt`
  (`[0-3s] … [3-8s] …`). 기본 참조는 첫 번째 승인 이미지다.

### 전후 비교 자료와 효능 시각화

[공통 준비 양식](shorts-template.pdf) 4쪽에 실제 촬영, 설명도, 시험 그래프를 구분해 기록한다.
원본 주소와 주석, 비교 조건, 기간, 근거 ID, 사용 권한을 함께 전달한다.
검토용 비교 자료와 인물 사진은 상품의 첫 프레임 후보에서 제외한다. 별도 자료는 자동으로 업로드하지 않는다.

기본 20초 구성에서 승인 특징이 탄력·보습·진정·광채 중 하나이면 5컷(모두 3초 이상)을 요청한다.
특징 문구는 `대표 효능: 탄력`처럼 별도 항목으로 전달한다. 대표 표기가 없으면 일치하는 첫 승인 특징을 쓴다.
피부 탄력 케어처럼 짧은 문구도 인식한다. 비교 이미지 설명이나 성분명에서 효능을 추론하지 않는다.
다색 제품에는 아래의 5컷 규칙이 우선한다.

| 시간 | 연출 |
|---|---|
| 0~3초 | 고민 제시 (첫 프레임부터 움직임, 고민 질문 자막) |
| 3~6초 | 제품 소개 |
| 6~10초 | 바르기: 얼굴이 보이는 거리에서 적은 양을 얇게 펴 바름 (초근접·두꺼운 흰 크림 금지) |
| 10~16초 | 모델의 얼굴을 계속 보여준다. 탄력은 볼을 손으로 감싸고 빛이 윤곽을 따라 흐르는 동작. 10~14초에는 승인된 비교 원본을 얼굴 아래에 표시한다. |
| 16~20초 | 미소 짓는 모델이 제품을 들고, 제품으로 끝남 (`packshot:` 사진이 있으면 마지막 프레임으로 고정) |

한 번에 20초를 생성한다. 2초 엔딩은 독립 생성 요청이 아니다.
비교 자료는 기본적으로 내부 검토용이다. 실제 전후 사진은 촬영 조건·기간·근거와 사용 권한을,
설명도는 출처·주석과 사용 권한을 검토한다. 별도 승인한 경우에만 아래 규칙을 적용한다.

1. 4쪽에서 수집한 좌우 합본 PNG/JPEG를 원본 그대로 보관한다. 미승인·참고용 ID는
   `comparison:internal:자료ID`를 사용한다. 모든 `comparison:` 자료는 시작 이미지에서 제외한다.
2. 광고용으로 확인한 자료는 `comparison:ad:diagram:특징ID:sha256` 또는
   `comparison:ad:photo:특징ID:sha256`을 image_id로 사용한다. sha256은 실제 파일의 64자리 소문자 해시다.
   이 ID와 근거 ID가 있는 이미지를 HITL 2에서 선택한다. 승인된 동일 상품의 대표 효능에 연결된 첫 합본을 쓴다.
3. B 실행 환경의 TEAMF_COMPARISON_DIR(기본 data/comparisons)에 해시를 파일명으로 확장자 없이 저장한다.
   외부 URL은 자동 다운로드하지 않는다. 실행 시 `uv run --locked --with pillow --with imageio-ffmpeg` 뒤에
   기존 실행 명령을 붙인다. Windows 외 환경은 TEAMF_KOREAN_FONT에 한글 폰트 경로를 지정한다.
4. HITL 3에서 원본 ID와 편집 지시를 확인한다. 제출 전에 파일 해시와 편집 도구를 확인한다.
   같은 서비스 인스턴스가 완료 영상을 받을 때 원본 비율과 주석을 유지한 채 합성하고 새 해시를 반환한다.
   14~16초는 연출 안내 자막, 10~14초는 설명도 또는 사진 구분 문구를 표시한다.
   10~14초에는 인물 영상 크기를 유지하고 y 790~1020px(턱 아래, 쇼츠 아래 20% UI 영역 위)에 비교 원본을 겹친다.
   합본이 없으면 모델 영상을 유지하고 안내 자막은 별도 편집한다. HITL 4에서 가독성과 시점을 확인한다.

### 시험 영상 1차 피드백 반영 (12/28)

| 문제 | 반영 |
|---|---|
| 0~2초 정지 사진 같은 훅 | 첫 컷 프롬프트에 "첫 프레임부터 움직임, 정지 포즈 금지"를 항상 붙인다. 첫 컷 자막(고민 질문)이 없으면 대본을 다시 만든다. |
| 마지막 제품 컷 라벨 깨짐·제품 2개 | HITL 2에서 `packshot:`으로 시작하는 ID로 승인한 실제 제품 사진을 Kling `end_image`(마지막 프레임)로 보낸다. 시작 이미지로는 쓰지 않는다. 사진이 없으면 HITL 3 설명에 경고를 표시한다. 전체 프롬프트에 "duplicate products" 금지를 추가했다. |
| 자막·대본의 구조 변화 표현 | "피부 구조", "무너진", "꺼진", "콜라겐 채움·생성·증가", "볼륨 채", "리프팅 효과", "시술", "필러", "주사"를 금지 표현에 추가했다. |
| 비교 사진 | 승인된 비교 사진은 기본으로 넣는다(`allow_comparison=True`). 사진 속 글씨는 원본 그대로 나가므로 HITL 2·3에서 문구와 근거를 확인한다. |

### 시험 영상 2차 반영: 컷 구성·표현·자막 (12/28)

| 문제 | 반영 |
|---|---|
| 2초 컷 4개로 장면이 끊김 | 효능 구성을 6컷(2·2·3·9·2·2초)에서 5컷(3·3·4·6·4초)으로 바꿨다. 모든 컷 3초 이상. 비교 사진 시간(10~14초)은 그대로. |
| 바르는 장면 초근접·흰 페인트 같은 크림 | 바르기 컷에 "얼굴이 보이는 거리, 콩알만큼 덜어 얇게 펴 바름, 초근접·두꺼운 흰 크림 금지"를 붙인다. |
| 탄력 동작이 문지르기로 나옴 | 피부 변형 대신 "볼을 감싸고 빛 쪽으로 얼굴을 들어 윤곽을 따라 빛이 흐르는" 동작으로 바꿨다. |
| 번들거림·옆얼굴에서 다른 사람처럼 보임 | 공통 화면 문장에 "satin healthy finish, not oily or sweaty", "frontal to three-quarter angles only, no full profile"을 넣었다. |
| 자막·AI 표시 없음 | 완료 영상에 컷별 자막(y 900~1020)과 위쪽 "AI 생성 · 가상인물" 표시를 항상 합성한다(`app/video/overlay.py`). 비교 사진이 나오는 10~14초에는 자막을 비운다. 도구가 없으면 제출 전에 멈춘다. 끄려면 `HiggsfieldVideo(captions=False)`. |
| 비교 카드가 아래 UI 영역을 가림 | 카드 최대 높이 230px, y 790~1020px로 옮겼다. |

내레이션 음성(TTS)과 1080p 최종본은 비용 확인 후 따로 정한다.

### 시험 영상 3차 반영: 실제 생성 결과 피드백 (12/28)

2차 시험(Kling 4.0, 50크레딧)을 우리 코드 전체 경로로 실제 생성했다. 끊김 0회, 실제 제품 라벨, 자막·AI 표시가 확인됐다.

| 문제 | 반영 |
|---|---|
| MCP `medias.value`에 https 주소를 보냄 | 실제 도구 명세상 업로드 ID(UUID)만 받는다. 승인 이미지가 Higgsfield 업로드 주소면 ID를 꺼내 보내고, 아니면 제출 전에 멈춘다(`media_id`). |
| 12~16초 배경이 창가로 바뀜 | 탄력 동작에서 "window light"를 뺐다. 효능 컷과 전체 프롬프트에 "같은 배경, 장소 변경 금지"를 넣었다. |
| 17초 얼굴→제품이 겹쳐 녹는 전환 | `end_image`를 쓰지 않는다. 모델은 끝까지 제품을 들고 있고, 마지막 2초는 편집에서 승인된 `packshot:` 사진을 화면 전체로 바꾼다(`[end_card:…]`, 배경은 사진 가장자리 색). |
| 첫 컷이 눈 감고 웃음(고민이 안 보임) | 첫 컷 동작에 "눈을 뜨고 약간 걱정하는 표정"을 붙인다. |
| 안내 문구 | 비교 사진 위 문구와 효능 컷 안내 자막을 쓰지 않는다(팀 결정). 효능 컷 자막은 대본 자막을 쓴다. |
| 비교 사진 글씨가 작음 | 최대 680x250, 바닥을 y 1020에 맞춰 키웠다. |
| 모델 이미지 비율 | 시작 이미지가 약 1:2여서 결과가 684x1372로 나왔다. 모델 이미지는 정확히 9:16(1080x1920)으로 준비한다. |

### 시험 영상 4차 반영: 화면 표시·손동작 (12/28)

| 문제 | 반영 |
|---|---|
| 화면 위 "AI 생성 · 가상인물" 표시 | 넣지 않는다(팀 결정). AI 생성 고지는 게시 단계(플랫폼 AI 표시 기능·설명란)에서 C와 처리 방식을 정한다. |
| 제품 소개 컷(4~6초) 턱 앞에서 튜브를 집게처럼 잡는 어색한 손 | 가슴 높이에서 한 손으로 편하게 세워 들고, 턱·입술에서 떨어지게 한다(`INTRO`). |
| 튜브 끝으로 얼굴에 바로 바름 | 손끝에 크림을 짜고 튜브를 내려놓은 뒤 손가락으로 펴 바른다(`APPLY`). |

### 내레이션 (12/28, 자막 대신)

- 기본 동작: 화면 자막 없이 차분한 여성 내레이션을 넣는다(`HiggsfieldVideo(voice=DEFAULT_VOICE, captions=False)`). 자막이 필요하면 `captions=True`.
- 문장: 승인 대본의 컷별 narration(`script.script`를 ' / '로 나눔). 대문자 약어는 한 글자씩 읽게 바꾼다(PDLLA → 피디엘엘에이).
- 음성: Higgsfield `generate_audio`. 엔진은 `voice_engine`으로 고른다(seed_audio·minimax·elevenlabs·qwen·seed_audio_1_5). Seed Audio 1.0은 한국어가 어색해 후보 5개(MiniMax 2·ElevenLabs·Qwen·Seed 1.5)를 들어 보고 **Seed Audio 1.5 + Hana**를 기본으로 정했다(줄당 약 0.24크레딧).
- 순서: HITL 3 승인 후 음성 줄들을 먼저 제출하고(실패하면 영상은 보내지 않음, 재시도 없음), 영상 제출. 영상이 끝나도 음성이 덜 끝났으면 PROCESSING.
- 합성: 각 줄 앞뒤 무음을 잘라 컷 시작에 맞추고 겹치면 뒤로 민다. 넘치면 간격을 줄이고, 그래도 넘치면 멈춘다(문장을 줄여야 함). 영상의 원래 소리(Kling 생성음)는 내레이션으로 바꾼다. 화면은 다시 인코딩하지 않는다.
- 2차 시험 결과: 5줄 합계 약 19.3초로 20초에 꽉 찬다. 대본 단계에서 컷별 문장을 "컷 길이 × 약 4음절" 안으로 쓰는 게 좋다.

### 제품 형태 고정 (12/28)

- 실제 제품 사진을 Higgsfield에 prop 요소로 한 번 등록하고(무료, 내 라이브러리), 그 ID를 승인 이미지 `element:<UUID>`로 넘긴다.
  영상 서비스는 이를 Kling 4.0 `kling_element_ids`(최대 7)로 보낸다. 모드는 image-to-video 유지(모델 사진이 첫 프레임).
- 대본 단계는 모든 영상에 "제품 1개, 모든 장면에서 모양·비율·캡·색·라벨 배치 동일, 휘거나 늘리거나 바꾸지 않음"을 붙이고,
  요소가 승인됐으면 "제품 참조 요소와 정확히 같게"를 더한다. `element:`는 시작 이미지로 쓰지 않는다.
- 쥬베시스 시험 요소: `f37c5c8f-11d4-4f1b-9fed-8ffe10a93602` (원본 제품 사진 업로드 ID `5c3d0b7a…`).
  A가 실제 제품 사진을 넘기면 같은 방식으로 등록한다. 견적(50크레딧)에서는 받아들여졌고, 실제 생성은 다음 시험에서 확인.

### LangGraph 연결 점검 (12/28)

모의 실행(`Workflow` + 실제 `BeautyCreative`·`HiggsfieldVideo`, 외부 서버만 가짜)으로 확인했다.

| 항목 | 결과 |
|---|---|
| B 구간(대본 → HITL 3 → 음성·음악·영상 제출 → 조회 → 합성 → HITL 4) | 동작. 4번 승인으로 SUCCEEDED(게시는 Mock)까지 감 |
| 조회 대기 | 그래프 `poll_video`는 대기 없이 3번만 조회(MAX_POLLS=3) → 실제처럼 5분 걸리면 바로 `MANUAL_REQUIRED(video_poll_limit)`. B 쪽에 `poll_wait`·`poll_interval`을 추가해 해결(실연동은 `poll_wait=600` 권장). 근본적으로는 C가 그래프에 조회 간격·마감 시간을 넣는 게 맞다. |
| 실제 서비스 연결 | `Workflow()`와 API(`create_app`)는 기본값이 Mock이고 API는 `mode: mock`만 받는다. 실제 실행에는 C가 `Workflow(creative=BeautyCreative(), video=HiggsfieldVideo(poll_wait=600))`처럼 넘기는 설정이 필요하다. |
| A 수집·분석 | `BeautyCollection`이 아직 `NotImplementedError` |
| C 게시(Drive·Sheets·Slack) | `ExternalPublication`이 아직 `NotImplementedError`, 그래프는 `MockPublication` 고정 |
| 자격 | 대본 생성에 `OPENAI_API_KEY`, Higgsfield는 실행하는 PC·서버에서 OAuth 로그인(`python -m app.video.oauth login`) 필요 |
| 승인 대기 중 HTTP | `poll_wait`를 쓰면 HITL 3 승인 요청이 영상 완료까지(약 5~6분) 응답을 기다린다. n8n 등 호출 측 타임아웃을 늘리거나, C가 조회를 비동기로 바꿔야 한다. |

### 다색 제품의 마지막 컷

HITL 2에서 승인한 특징에 `색상 옵션: 01 코랄, 02 로즈, 03 베리`처럼 입력한다.
각각 `색상: 01 코랄` 형식으로 전달해도 된다. 대표색은 승인된 `대표색: 01 코랄`,
목록과 정확히 일치하는 Product.option_label, 첫 승인 색상 순으로 선택한다.
대표색 특징과 근거 ID를 공유하는 이미지를 우선한다. 같은 근거에 여러 색이 있으면 대표색 사진을 먼저 선택한다.
승인 색상이 두 가지 이상이면 기본 5컷 중 1~4컷은 대표색을 유지하고 마지막에만 대표색과 다른 색 최대 두 가지를 보여준다.
단일 색상, 수량, 포장 배색은 기존 구성을 유지한다. HITL 3에서 색상명과 영문 번역을 대조하고 HITL 4에서 실제 발색을 확인한다.

## 품질 리뷰 반영: 해상도·컷 구성·손·최종본 검사 (12/28)

| 항목 | 바뀐 점 |
|---|---|
| 해상도 | 합성이 항상 720x1280으로 줄이던 버그 수정. `HiggsfieldVideo(resolution="1080p")`면 최종본도 1080x1920. 비교 사진·제품 화면·문구는 확대하지 않고 출력 크기로 직접 그린다(720 기준 좌표 × 1.5). 인코딩은 합성 때 1번(crf 16), 내레이션은 영상 복사. |
| 컷 구성 | 3/3/4/7/3초(고민·소개·바르기·효능·마무리). 효능 10~17초, 비교 사진 11~17초 6초. 10초가 컷 경계라 10초씩 나눠 생성 유지. 마지막 3초 중 2초는 실제 제품 사진. |
| 손·연속성 | 제품은 왼손, 바르기는 오른손, 바르는 쪽(오른쪽 볼 등) 고정, 다음 장면까지 유지. "본인 두 손만, 다른 사람 손 없음"을 모든 영상 공통 문장에 넣음. |
| 공통 촬영 기준 | 눈 깜빡임·호흡, 잔머리, 과한 보정 금지, 느린 가감속, 자연스러운 미소, 급한 확대·회전 금지. 금지어에 손 변형·다른 사람 손·과장된 표정 추가. 전체 프롬프트 약 2,800자(Kling 4.0 명세에 길이 제한 표기 없음). |
| 최종본 검사 | 합성·내레이션까지 끝난 영상을 다시 검사해 `.qa.json`의 `final_warnings`에 남긴다: 해상도·비율·길이, 음성 트랙, 합성 이미지가 화면 밖으로 잘림, 비교 사진이 아래 20% 가림·노출 6초 미만, 내레이션이 장면보다 먼저 시작/다음 장면으로 넘어감, 엔드카드 제품명 두 줄 초과. 원본 문제(`warnings`, 재생성 권장)와 구분: 최종본 문제는 재편집으로 고친다. |

반영하지 않은 것: 탄력 "손가락으로 피부를 올렸다 놓기"(리프팅 효과 연출로 읽힐 위험, 피부 변형은 영상 모델이 잘 못 만듦),
인물·손·로고 변화 자동 판정(이미지 판단 AI 필요·정확도 낮음, HITL 4에서 사람이 확인).
마지막 프레임으로 이어 생성하기는 업로드 단계가 필요하고 실제 생성으로 비교해야 해 다음 단계로 둔다.

## 어떤 제품이 와도: 제형·부위·효능 반영 (12/28)

시험 제품(튜브형 크림)에 맞춘 고정 문장을 없앴다. 대본 생성 때 받은 상품명·승인 특징으로 제형과 바르는 부위를 판단하고
(`app/creative/product_form.py`), 제품 소개·바르기·첫 컷 고민·효능 장면 문장을 그 제품에 맞춰 만든다.

- 제형: 클렌저, 쿠션, 스틱, 립, 미스트, 패드, 시트 마스크, 토너, 앰플·세럼(방울), 튜브, 펌프, 크림·로션(용기 미확정), 모름(일반).
  상품명에 여러 단어가 있으면 가장 뒤의 단어(보통 유형)를 쓴다. 용기를 모르면 "레퍼런스 이미지의 용기대로"라고만 쓰고 튜브·병을 단정하지 않는다.
- 바르는 부위: 얼굴(볼), 입술, 눈가, 몸(팔). 효능 장면과 첫 컷 고민 동작이 부위에 맞게 바뀐다.
- 효능: 탄력, 보습, 진정, 광채, 미백, 톤업, 주름, 모공, 자외선(차단), 발색. 미백·주름·자외선은 기존대로 인증 특징이 있을 때만 대본에 쓸 수 있다.
- 대본 LLM 지시의 바르기 규칙도 제품별 문장으로 바뀐다. 금지어도 제형별(크림류만 "두꺼운 흰 페이스트").
- 판단 결과는 마지막 컷 설명에 "제형 판단: … · 바르는 부위: …"로 남아 HITL 3에서 사람이 확인한다. 틀리면 반려 사유로 적어 재생성.
- 한계: 공통 스키마에 제품 유형 칸이 없어 단어로 추정한다. A 담당 수집 단계에서 제형·용기 정보를 승인 특징(예: "제형: 펌프형 세럼")으로 넣어 주면 더 정확하다.

## 영상 품질 기준: 생성 단계 규칙 (12/28)

한 편을 고치는 대신, 어떤 제품이 들어와도 처음 생성할 때 품질이 나오도록 하는 규칙이다. 모두 코드로 적용되어 있다.
🔍 표시는 프롬프트 규칙이라 실제 생성 결과로 효과를 확인해야 하는 항목이다.

### 생성 전 (비용 쓰기 전에 막기)
| 규칙 | 위치 | 이유 |
|---|---|---|
| 시작 이미지는 9:16, 1080×1920 이상. 아니면 제출 전 `ValueError` | `HiggsfieldVideo(check_start_image=True)` | 시험 이미지 684×1372: 화질 저하·비율 문제 |
| 모델 사진 배경색과 제품 사진 배경색 차이가 크면 경고(품질 보고서에 기록) | `_start_image_warnings` | 마지막 제품 화면에서 색이 튐 |
| 제품 사진(`packshot:`)·제품 요소(`element:`) 없으면 마지막 컷 설명에 경고 → HITL 3에서 보임 | `generate_script` | 없으면 제품 모양·라벨이 매번 달라짐 |
| 비교 사진 설명에 "비교 사진 속 문구 법률 검토 필요" 표시 | `apply_effect` | 이미지 속 문구는 코드로 검사 불가 |
| 컷별 내레이션 길이 검사(초당 약 4.5음절 + 1.5음절 여유, 영문 약어는 글자당 2음절) | `validate_plan` | 말이 장면보다 길어지는 것 방지 |

### 생성 방식
| 규칙 | 위치 | 이유 |
|---|---|---|
| 20초를 10초 컷 경계에서 나눠 2번 생성 후 연결(같은 시작 이미지·제품 요소·고정 문구). 10초가 컷 경계가 아니면 1번 | `split_at=10`, `build_parts` | 길수록 뒤쪽에서 얼굴·배경·제품이 바뀜 🔍 |
| 해상도 설정: 시험 `720p`(기본), 최종 `1080p` | `resolution=` | 화질과 비용 균형 |
| 첫 컷: 효능별 고민 동작(눈 뜨고, 첫 프레임부터 움직임) | `effects.HOOKS` | 첫 2초 이탈 방지 🔍 |
| 같은 배경·장소 유지, 제품 1개 같은 모양, 손동작·바르는 방식 | 기존 규칙 | 🔍 |

나눠 생성할 때 비용은 같은 총 길이 기준(10초+10초)이다. 앞부분 제출 후 뒷부분 제출 결과가 불확실하면
`SPLIT_SUBMIT_PARTIAL`(UNKNOWN)로 멈추고 자동으로 다시 보내지 않는다. 작업 ID는 `id1+id2`로 기록한다.

### 생성 후 자동 처리
| 규칙 | 위치 | 이유 |
|---|---|---|
| 마지막 2초 실제 제품 사진(화면 꽉 채움) + 0.4초 디졸브 | `end_card_layer`, `render` 페이드 | 뚝 끊김 방지, 라벨 정확 |
| 엔드카드 문구: 제품명 + "올리브영/쿠팡에서 만나보세요"(배경 밝기에 따라 글자색 자동) | `[end_text:…]`, `end_text_layers` | 자막이 없어 마지막에 정보 필요 |
| 내레이션(목소리만) + 처음부터 배경음악 | 기존 | |
| 자동 품질 검사: 계획에 없는 장면 끊김, 배경·화면 구성 급변, 비율. 결과를 영상 옆 `<영상>.qa.json`에 저장, 문제 있으면 `recommend_regenerate: true` | `app/video/quality.py` | HITL 4에서 볼 곳을 바로 알려줌 |

검증: 12/28 시험 원본(v2 생성분)에 검사를 돌리면 11.2초 배경 변경(보라 벽→커튼), 16.2초 화면 구성 급변,
16.8초 제품 모양 변형, 684×1372 비율을 잡았다(사람이 리뷰에서 지적한 문제와 일치). 계획된 컷 경계(3·6·10·16초)는 제외한다.
얼굴 변화는 저해상도 밝기로는 믿을 만하게 잴 수 없어 검사하지 않고 HITL 4에서 사람이 본다.

C 담당 연결 시 참고: VideoResult 스키마는 바꾸지 않았다. 품질 보고서는 `artifact_ref` 옆 `.qa.json` 파일이다.
HITL 4 메시지에 이 파일 내용을 붙이려면 C 쪽 연결이 필요하다.

## 영상 생성 (`submit_video`, `get_video_status`)
- 서버 `https://mcp.higgsfield.ai/mcp` (MCP Streamable HTTP). 도구 `generate_video`, `job_status`.
- 인증은 아래 OAuth 공급자 또는 기존 환경변수 `HIGGSFIELD_MCP_TOKEN`을 사용한다.
- 제출 입력 예:
  ```json
  {"params": {"model": "kling4_0", "prompt": "<승인된 video_prompt>", "duration": 20,
              "aspect_ratio": "9:16", "mode": "image-to-video", "resolution": "720p",
              "medias": [{"role": "start_image", "value": "<승인 이미지 URL>"}]}}
  ```
- 중복 방지: MCP에는 중복 방지 키가 없어 **제출은 재시도하지 않는다.** 응답을 못 받으면 `UNKNOWN`
  (`SUBMISSION_UNKNOWN`)으로 넘기고, 같은 operation_id는 다시 보내지 않는다. 인증 거절은 `FAILED`.
- 조회: queued/processing → `PROCESSING`, completed → 영상 내려받아 `artifact_ref`(임시 파일 경로)·`video_sha256`,
  failed/nsfw/canceled → `FAILED`, ID 불일치·조회 오류 → `UNKNOWN`. 조회는 최대 2번, 새 영상을 만들지 않는다.

## 임시값과 미해결 사항 (팀 합의 필요)
- **운영 인증**은 실행 계정별로 설정한다. 로컬 Windows 자격 증명은 학용님 서버나 Docker에 복사되지 않는다.
- **크레딧**: 생성 응답에는 사용 크레딧이 없다. 기본 `used_credits`는 예상 크레딧이다. Kling 4.0 20초 약 50크레딧(초당 2.5, 생성 화면 확인값), 한도 50.
  예상 크레딧과 한도는 영상만 계산한 값이다. 음성(Hana, Seed Audio 1.5)은 한 줄에 0.32크레딧(12/29 거래 내역 확인, 견적 도구 0.16과 다름),
  배경음악 약 3크레딧이 별도로 들어 20초 영상 실제 비용은 약 55크레딧이다.
- **첫 장면 이미지**: 계약상 승인된 상품 이미지여야 한다(`VideoRequest` 검증).
  사람 모델 얼굴 이미지를 쓰려면 계약 변경 또는 HITL 2 이미지 목록에 넣는 방식을 합의해야 한다.
- **MCP 응답 형식**: `results[0].id`, `job.status`, `results.rawUrl`은 이전 n8n 연동에서 쓰던 형식이다.
  실제 토큰으로 한 번 확인한 뒤 고정해야 한다.
- 로컬 Windows에서 OAuth 로그인 후 실제 MCP 도구 목록을 조회해 `generate_video(params)`, `job_status(jobId)`, `estimate_video_cost(params)`의 입력 필드를 확인했다. 실제 영상 생성, 다운로드, 비용 검증은 아직 진행하지 않았다.

## 실행

### 로컬 OAuth 연결

실행할 Windows 계정에서 아래 명령을 사용한다. 첫 로그인은 공개 클라이언트를 등록하고 브라우저에서 동의를 받는다.
콜백은 127.0.0.1 포트 48931에서 5분간 대기한다. 토큰은 Windows 자격 증명 관리자에 저장한다.
갱신 토큰이 발급된 경우 만료 60초 전부터 다음 요청 시 갱신한다. 갱신이 거절되면 다시 로그인한다.
공용 의존성을 변경하지 않도록 keyring은 uv 실행 시 추가한다.

```powershell
uv run --locked --with keyring python -m app.video.oauth login
uv run --locked --with keyring python -m app.video.oauth check
```

`check`는 MCP 도구 목록과 최상위 인자 이름만 확인한다. 영상 생성이나 결과 조회를 실행하지 않는다.

### C 담당자 연결 예시

```python
from app.creative.service import BeautyCreative
from app.orchestration.workflow import Workflow
from app.video.oauth import access_token
from app.video.service import HiggsfieldMcp, HiggsfieldVideo

mcp = HiggsfieldMcp(token_provider=access_token)
workflow = Workflow(creative=BeautyCreative(), video=HiggsfieldVideo(mcp))  # 자막 합성: uv run --with pillow --with imageio-ffmpeg
```

위 예시는 B 서비스 주입만 보여준다. 기본 API는 여전히 Mock이다. 실제 대본에는 OPENAI_API_KEY가 필요하다.
실제 실행 전 승인된 이미지와 비용 한도, 운영 DB와 작업 장부를 설정한다.
현재 그래프는 대기 없이 최대 3회 조회하므로 C 담당자가 실제 조회 간격과 종료 시각을 설정해야 한다.
생성 요청이 불명확하면 기존 작업을 확인하고 자동 재제출하지 않는다. 그래프의 작업 장부가 재시작 이후 중복을 차단해야 한다.
기본 used_credits는 추정치이므로 실제 청구로 기록하지 않는다. 실제값은 아래 "실제 사용 크레딧" 방식으로 잰다.
영상 완료 여부는 모의 테스트와 별도로 검증한다.

### 모의 테스트
```bash
uv run --locked python -m unittest discover -v
```

## 프롬프트 다이어트 (12/29)

제품 6종(틴트·선크림 튜브·쿠션·세럼·바디로션 펌프·아이크림)으로 최종 영상 프롬프트를 뽑아 검토하고 고쳤다. 외부 호출 없음.

- 순서: 화면 느낌 → **고정 규칙(같은 사람·배경, 제품 형태, 손)** → 컷별 → 촬영 기준·금지 목록. 영상 모델은 앞쪽 지시를 더 잘 지키므로 망가지면 재생성해야 하는 규칙을 컷보다 앞에 둔다. 10초씩 나눠 생성할 때도 두 부분 모두 같은 앞머리·꼬리를 붙인다.
- 중복 제거: 같은 뜻 반복 문장(눈 뜨고 걱정하는 표정, 화면 거리, 제품 1개, 끝까지 들고 있기, 피부 질감, 다른 사람 손)을 한 번만 쓴다. 길이 약 11% 감소(2,720~2,895자 → 2,411~2,558자, 가짜 대본 기준).
- 고친 오류: 입술(복수)에서 문법 오류(`lips feels`), 튜브 문장 깨짐, 바디 제품 모순(제품 든 왼손의 팔에 바르기 → 덜어낸 뒤 내려놓기, 효능 장면은 팔이 보이는 미디엄 샷).
- 실제 생성 확인 전: 순서 변경 효과는 크레딧 충전 후 시험에서 확인한다.

### 실제 대본 시험 (12/29, GPT-6 Luna 2회)

크림 튜브(탄력)·바디로션 펌프(보습)로 실제 대본을 만들었다(각 10~23초, 검증 통과). 영상 생성은 하지 않았다.

- 문제: 대본 LLM이 쓴 영어 화면 문장이 같은 컷의 고정 문장과 충돌했다(라벨을 돌려라 ↔ 정면, 제품을 화장대에 세움 ↔ 손에 듦, 볼 만지기 + 턱선 쓸기). 같은 바르기 동작이 두 번 들어가고 컷마다 카메라 움직임이 달랐다. 프롬프트 3,207~3,472자.
- 수정: 효능 구성(3/3/4/7/3초)은 컷 동작을 코드가 정하므로 LLM 화면 문장을 쓰지 않는다. 컷마다 카메라 움직임 1개(고정·고정·고정·느린 푸시인·느린 풀백). HITL 3에서 보는 컷 설명도 실제 화면과 같게 바꿨다. 대사·자막은 LLM 것을 쓴다. 내레이션에 '오른쪽 볼' 같은 연출 지시 금지.
- 결과: 같은 제품으로 다시 만들면 2,394~2,421자, 충돌 없음.

## 10초+10초 연결: 마지막 프레임 이어 받기 + 디졸브 (12/29)

두 부분을 같은 시작 사진에서 만들면 10초 지점에서 자세·손·표정이 처음 사진으로 튀고, 클로즈업 컷이 가슴 위 구도에서 시작한다.

- 이어 받기(`HiggsfieldVideo(chain=True)`, 기본): **제출(`submit_video`) 안에서 끝낸다.** 앞부분(0~10초)을 보내고 끝날 때까지 조회만 하며 기다린다(최대 `chain_wait`, 기본 900초). 끝나면 마지막 프레임을 뽑아 Higgsfield에 올리고(`media_upload` → PUT → `media_confirm`, 비용 없음) 그 프레임을 시작 이미지로 뒷부분을 한 번 보낸다. 제출 결과의 작업 ID가 처음부터 `id1+id2`다.
- C 그래프와 맞춤(12/29, PR #2 머지 후): 처음에는 상태 조회 중에 뒷부분을 보내 ① 조회가 쓰기를 하고 ② 작업 ID가 `id1`→`id1+id2`로 바뀌어 그래프가 `MANUAL_REQUIRED`로 멈췄다. 제출 안으로 옮겨 상태 조회는 조회만 하고 ID도 바뀌지 않는다. 제출이 끝나면 기억할 이어 받기 상태가 없어 재시작에도 안전하다(제출 도중 죽으면 그래프가 `video_request_outcome_unknown`으로 멈추고 다시 보내지 않는다).
- 실패 처리: 앞부분 확정 실패는 `FAILED`(뒷부분 안 보냄). 앞부분이 대기 시간 안에 안 끝나면 `CHAIN_FIRST_TIMEOUT`(UNKNOWN, 작업 ID `id1`). 프레임 추출·업로드는 뒷부분 비용 전이라 한 번 더 시도하고, 그래도 실패하면 `CHAIN_FRAME_FAILED`. 뒷부분 제출 응답이 불확실하면 `SPLIT_SUBMIT_PARTIAL`, 서버가 받기 전 거절이면 `SPLIT_SECOND_REJECTED`. 어느 경우도 다시 보내지 않는다.
- 디졸브: 이어 붙일 때 연결 지점에 0.3초 디졸브(`quality.SEAM_FADE`). 앞부분 끝 프레임을 0.3초 늘려 겹치므로 전체 길이는 20초 그대로.
- 대가: 앞부분이 끝나야 뒷부분을 보내므로 생성 시간이 약 2배(약 10~12분). 제출 단계가 5~6분 걸린다. 그래프 제한 시간(`poll_deadline`)은 HITL 3 승인부터 재므로 `TeamFWorkflow`는 1800초로 준다. 크레딧은 같다.
- 실제 영상에서 연결이 자연스러운지는 생성 시험에서 확인한다.

## 내레이션 합성 멈춤 수정 (12/29)
- 증상: Windows ffmpeg 7.1(imageio-ffmpeg 0.6.0)에서 음성 입히기(`narration.mix`)가 끝나지 않고 300초 시간 초과. 끝없는 음성(`apad`)에 `-shortest`를 쓴 명령이 화면 복사 스트림이 끝나도 멈추지 않았다(이 PC에서 명령만 따로 돌려도 재현, Linux CI는 통과).
- 수정: `-shortest` 대신 영상 길이로 직접 자른다(`-t`). 길이를 안 주면 영상에서 읽는다. 같은 명령이 0.3초에 끝난다.

## 실제 사용 크레딧 (12/29)
- C 그래프는 integration 모드에서 `usage_basis`가 `provider_verified`가 아니면 HITL 4 전에 `credit_usage_unverified`로 멈춘다.
- `HiggsfieldVideo(measure_credits=True)`(Team F 설정은 켜져 있음): 첫 지출(음성) 직전에 Higgsfield 거래 내역(`transactions`)의 가장 최근 시각을 기준점으로 잡고, 완료 때 그 뒤 거래를 합한다.
  - `used_credits` = 기준점 뒤 Kling 영상 지출 합(올림). 음성·음악 지출은 `other`로 따로 적는다.
  - 항목별 내역(모델 이름·크레딧·시각)은 품질 보고서(`*.qa.json`)의 `credits`에 남는다.
  - 거래 내역을 못 읽거나 영상 지출이 안 보이면 추정치 대신 `None`을 넘긴다(그래프가 수동 확인).
- 조건: 거래 내역에 작업 ID가 없어 시각으로 묶는다. 실행 중 같은 Higgsfield 계정에서 다른 생성을 하지 않는다.
- 실행 진입점에서 이 값을 근거로 `usage_basis="provider_verified"`를 넘긴다(C와 확인 필요). C 코드는 바꾸지 않는다.

## 금지 표현이 든 승인 특징 (12/29)
- 수집 특징은 상세 페이지 원문을 옮기므로 금지 표현(치료·재생·100% 등)이 있을 수 있다. 이런 특징을 대본 LLM에 넘기면 그대로 옮겨 써서 대본 검사에 두 번 다 걸렸다.
- 이제 그런 특징은 대본 재료에서 빼고, 마지막 컷 설명에 "광고 문구에서 뺀 승인 특징: F…"로 남겨 HITL 3에서 보이게 한다. 모두 빠지면 LLM 호출 전에 멈춘다.
- "개선"은 기능성 화장품 표현(주름 개선 등)이라 승인 특징에 "기능성"과 함께 있을 때만 허용한다. 미백·주름·자외선 규칙과 같은 방식이다.

## 실행 진입점에 넘길 B 쪽 설정
- `TeamFWorkflow(db_path, checkpoint_path, collection=…)`: 대본 `BeautyCreative()`(OPENAI_API_KEY 필요), 영상 `HiggsfieldVideo(HiggsfieldMcp(token_provider=access_token), split_at=10, chain=True, poll_wait=720, measure_credits=True)`, `poll_deadline=1800`을 기본으로 쓴다.
- Higgsfield 로그인: 실행 PC 키링(`app.video.oauth`, `uv run --with keyring`).
- 고정 모델 사진: 환경변수 `TEAMF_MODEL_URL` 또는 `output/teamf-model.url`(git 제외). 등록 사진은 원본과 픽셀 대조를 통과해야 한다.
- 실행 중 같은 Higgsfield 계정에서 다른 생성 금지(크레딧 측정 조건). 한 편 약 55크레딧, 10초+10초 생성 약 10~12분.

## 실제 연동 실행 (초안, C 검토 필요)
- `TeamFWorkflow`는 C `Workflow` 인자(`publication`, `mode`, `usage_basis`, `poll_interval` 등)를 그대로 넘긴다. 영상 기본값은 `team_video()`.
- `scripts/run_live.py`: A `BeautyCollection` + B 대본·영상 + C `ExternalPublication.from_env()`를 integration 모드로 묶어 기존 API(`create_app`)에 넣는다. 기본 API는 그대로 Mock.
  - `ENABLE_EXTERNAL_WRITES=approved-test-only`와 필요한 환경변수가 모두 있어야 켜진다(값은 출력하지 않음). 실행 전 C의 `contract_preflight`로 인자를 맞춰 본다.
  - Higgsfield 로그인(키링) 때문에 Docker가 아니라 PC에서 실행: `uv run --locked --env-file .env --group video --with keyring python -m scripts.run_live`
  - DB는 Mock과 분리(`live-workflow.db`, `live-checkpoints.db`).
- n8n(Docker): URL `http://host.docker.internal:8000/jobs`, Body에 `source_url`(올리브영 랭킹 `getBestList.do`) 추가. Docker의 Mock API 컨테이너는 멈추고 실행한다(같은 8000 포트).
