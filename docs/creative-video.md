# B 광고 기획·영상 제작 (feat/creative-video)

## 구현 범위
| 파일 | 내용 |
|---|---|
| `app/creative/service.py` | `BeautyCreative.generate_script`: 승인 특징·이미지 → LLM → 검증 → `AdScript` |
| `app/video/service.py` | `HiggsfieldVideo.submit_video` / `get_video_status`: Higgsfield MCP로 제출·조회, 완료 영상 임시 저장·해시 |
| `tests/test_creative_service.py`, `tests/test_video_service.py` | 외부 호출 없는 단위 테스트 (가짜 LLM, `httpx.MockTransport`) |

Mock(`mock.py`)과 공통 계약은 바꾸지 않았다.

## 대본 생성 (`generate_script`)
- 입력: `Product`, `VerifiedFeature` 목록, `VerifiedImage` 목록, `version`, `feedback`, `previous`.
- LLM에는 승인 특징의 `feature_id`·`claim`만 보낸다. LLM은 주입 가능(`llm=`), 기본은 OpenAI Responses API(`OPENAI_API_KEY`).
- 기본값: Kling 4.0(`kling4_0`), 20초, 5컷, 9:16.
- 코드 검사(실패 시 오류 내용을 붙여 1회 재요청, 그래도 실패면 `ValueError`):
  - `used_feature_ids` ⊆ 승인 특징, 대표 효능 포함
  - 컷 수, 컷 길이(3초 이상 정수), 길이 합계
  - 금지 표현(의약품 오인·효과 보장·경험담·전후 비교), 미백·주름·자외선은 승인 특징에 근거가 있을 때만
  - 영상 프롬프트는 영어(한글이 있으면 화면에 글자가 생길 수 있음)
- 출력: 컷별 프롬프트는 `scenes[].video_prompt`, 전체 프롬프트는 시간 순서로 합친 `video_prompt`
  (`[0-3s] … [3-8s] …`). 첫 장면 이미지는 첫 번째 승인 이미지.

## 영상 생성 (`submit_video`, `get_video_status`)
- 서버 `https://mcp.higgsfield.ai/mcp` (MCP Streamable HTTP). 도구 `generate_video`, `job_status`.
- 인증: OAuth 액세스 토큰 `HIGGSFIELD_MCP_TOKEN` (환경변수만, 커밋 금지).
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
- **토큰 발급·갱신**: Higgsfield MCP OAuth 토큰을 어떻게 받아 환경변수에 넣을지 정해야 한다.
  `.env.example`에 `HIGGSFIELD_MCP_TOKEN=` 추가가 필요하다(C 담당 파일).
- **크레딧**: 응답에서 사용 크레딧을 확인하지 못했다. `used_credits`는 예상 크레딧이다. Kling 4.0 20초 약 50크레딧(초당 2.5, 생성 화면 확인값), 한도 50.
- **첫 장면 이미지**: 계약상 승인된 상품 이미지여야 한다(`VideoRequest` 검증).
  사람 모델 얼굴 이미지를 쓰려면 계약 변경 또는 HITL 2 이미지 목록에 넣는 방식을 합의해야 한다.
- **MCP 응답 형식**: `results[0].id`, `job.status`, `results.rawUrl`은 이전 n8n 연동에서 쓰던 형식이다.
  실제 토큰으로 한 번 확인한 뒤 고정해야 한다.
- 실제 호출 시험은 하지 않았다(토큰·비용 승인 전).

## 실행
```bash
uv run --locked python -m unittest discover -v
```
