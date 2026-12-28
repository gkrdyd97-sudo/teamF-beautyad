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
| 완료 → 임시 영상·크레딧 기록 | B → C | `COMPLETED` + `artifact_ref`·`video_sha256`·`used_credits`(예상값) |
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

### 다색 제품의 마지막 컷

HITL 2에서 승인한 특징에 `색상 옵션: 01 코랄, 02 로즈, 03 베리`처럼 입력한다.
각각 `색상: 01 코랄` 형식으로 전달해도 된다. 대표색은 승인된 `대표색: 01 코랄`,
목록과 정확히 일치하는 Product.option_label, 첫 승인 색상 순으로 선택한다.
대표색 특징과 근거 ID를 공유하는 이미지를 우선한다. 같은 근거에 여러 색이 있으면 대표색 사진을 먼저 선택한다.
승인 색상이 두 가지 이상이면 기본 5컷 중 1~4컷은 대표색을 유지하고 마지막에만 대표색과 다른 색 최대 두 가지를 보여준다.
단일 색상, 수량, 포장 배색은 기존 구성을 유지한다. HITL 3에서 색상명과 영문 번역을 대조하고 HITL 4에서 실제 발색을 확인한다.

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
- **크레딧**: 응답에서 사용 크레딧을 확인하지 못했다. `used_credits`는 예상 크레딧이다. Kling 4.0 20초 약 50크레딧(초당 2.5, 생성 화면 확인값), 한도 50.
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
현재 used_credits는 추정치이므로 실제 청구로 기록하지 않는다. 실제 비용을 확인하지 못하면 별도 표시하거나
수동 확인으로 넘기도록 C와 합의한다. 영상 완료 여부는 모의 테스트와 별도로 검증한다.

### 모의 테스트
```bash
uv run --locked python -m unittest discover -v
```
