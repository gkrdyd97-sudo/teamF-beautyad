"""B 담당: HITL 3 승인 이후 Higgsfield MCP로 영상 생성 요청과 상태 조회. 최종 저장(Drive 등)은 C.

- 서버: https://mcp.higgsfield.ai/mcp (MCP Streamable HTTP, JSON-RPC). 도구 `generate_video`, `job_status`.
- 인증: OAuth 토큰 공급자 또는 HIGGSFIELD_MCP_TOKEN을 사용한다. 저장소·로그에 남기지 않는다.
- MCP `generate_video`에는 중복 방지 키가 없다. 그래서 제출은 재시도하지 않는다.
  응답을 못 받으면 생성 여부를 모르므로 UNKNOWN으로 넘기고 운영자가 기존 작업을 확인한다.
  같은 프로세스 안에서는 operation_id별 결과를 기억해 두 번 보내지 않는다(그래프 측 operation 장부와 이중 방지).
- 사용 크레딧: 생성 응답에는 없다. 기본은 승인된 대본의 예상 크레딧(추정치)이다.
  measure_credits=True면 Higgsfield 거래 내역(transactions)에서 이번 제출 뒤 생긴 영상 지출을 합한 실제값을 쓴다.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import subprocess
import time
import math
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from app.shared.schemas import VideoRequest, VideoResult
from app.video.comparison import COMPARISON_WINDOW, prepare_comparison
from app.video.narration import (DEFAULT_ENGINE, DEFAULT_VOICE, mix, music_params, narration_lines, prepare_clip,
                                 schedule, tts_params)
from app.video.production import Production, approved_tag
from app.video.overlay import (END_FADE, SIZES, WIDTH, caption_layers, fits, edge_color, end_card_layer, end_text_layers, render,
                               tools)
from app.video.quality import check as quality_check, concat, final_check, last_frame, write_report

END_CARD_SECONDS = 2

MCP_URL = "https://mcp.higgsfield.ai/mcp"
PROTOCOL_VERSION = "2025-06-18"

# provider_model → (최소초, 최대초, 고정 파라미터). Higgsfield 모델 정보(models_get, 2026-12-26)로 확인한 값.
MODELS: dict[str, tuple[int, int, dict[str, Any]]] = {
    "kling4_0": (3, 30, {"mode": "image-to-video", "resolution": "720p"}),
}
ASPECT_RATIOS = {"9:16", "16:9", "1:1", "21:9"}
RUNNING = {"queued", "pending", "processing", "in_progress"}
FAILED = {"failed", "nsfw", "canceled", "cancelled"}
DONE = {"completed", "succeeded"}
MAX_VIDEO_BYTES = 300 * 1024 * 1024


def check_production(provider_model: str | None, duration: int, aspect_ratio: str) -> None:
    """제작 조건 검사. 3단계(HITL 3 전)와 제출 직전에 같은 기준으로 쓴다."""
    if provider_model not in MODELS:
        raise ValueError(f"지원하지 않는 영상 모델: {provider_model}")
    low, high, _ = MODELS[provider_model]
    if not low <= duration <= high:
        raise ValueError(f"{provider_model} 길이 범위 {low}~{high}초 (요청 {duration}초)")
    if aspect_ratio not in ASPECT_RATIOS:
        raise ValueError(f"지원하지 않는 화면 비율: {aspect_ratio}")


UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


def media_id(url) -> str:
    """MCP medias.value는 https 주소가 아니라 Higgsfield 업로드 ID(UUID)다(실제 도구 명세 확인, 12/28).
    승인 이미지 주소가 Higgsfield 업로드 주소(.../<UUID>.png)면 ID를 꺼내고, 아니면 제출 전에 멈춘다."""
    text = str(url)
    if re.fullmatch(UUID, text):
        return text
    match = re.fullmatch(r"https://[a-z0-9.-]+\.cloudfront\.net/[^?#]*/(" + UUID + r")\.(?:png|jpe?g|webp)", text)
    if not match:
        raise ValueError("Higgsfield에 업로드된 이미지(ID 또는 업로드 주소)만 영상 입력으로 쓸 수 있음")
    return match[1]


END_TEXT = re.compile(r"\[end_text:([^|\]]+)\|([^\]]+)\]")
START_MIN = (1080, 1920)          # 시작 이미지 최소 크기(9:16)
COLOR_GAP = 60                    # 모델 사진·제품 사진 배경색 차이 경고 기준(RGB 채널 최대 차)
END_CARD = re.compile(r"\[end_card:(packshot:[^\]\s]+)\]")
MAX_IMAGE_BYTES = 20 * 1024 * 1024


class McpError(RuntimeError):
    pass


class HiggsfieldMcp:
    """최소 MCP 클라이언트: initialize 후 tools/call. 응답은 JSON 또는 SSE 모두 처리."""

    def __init__(self, client: httpx.Client | None = None, *, url: str = MCP_URL,
                 token: str | None = None, timeout: float = 60.0,
                 token_provider: Callable[[], str] | None = None):
        if token_provider and url != MCP_URL:
            raise ValueError("OAuth requires the Higgsfield MCP endpoint")
        self._token_provider = token_provider
        self.client = client or httpx.Client(timeout=timeout)
        self.url, self._token = url, token
        self._session: str | None = None
        self._next_id = 0

    def _headers(self) -> dict[str, str]:
        if self._token_provider:
            try:
                token = self._token_provider()
            except Exception as exc:
                raise McpError("AUTH_LOGIN_REQUIRED") from exc
        else:
            token = self._token or os.environ.get("HIGGSFIELD_MCP_TOKEN", "")
        if not token:
            raise RuntimeError("HIGGSFIELD_MCP_TOKEN 미설정")
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": PROTOCOL_VERSION}
        if self._session:
            headers["Mcp-Session-Id"] = self._session
        return headers

    def _rpc(self, method: str, params: dict | None = None, *, notify: bool = False) -> dict:
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notify:
            self._next_id += 1
            msg["id"] = self._next_id
        resp = self.client.post(self.url, json=msg, headers=self._headers())
        if resp.status_code in (401, 403):
            raise McpError(f"AUTH_{resp.status_code}")
        resp.raise_for_status()
        if session := resp.headers.get("mcp-session-id"):
            self._session = session
        if notify:
            return {}
        body = self._parse(resp)
        if "error" in body:
            raise McpError(f"RPC_ERROR {body['error'].get('code')}")
        return body.get("result", {})

    @staticmethod
    def _parse(resp: httpx.Response) -> dict:
        if "text/event-stream" in resp.headers.get("content-type", ""):
            for line in resp.text.splitlines():
                if line.startswith("data:"):
                    data = json.loads(line[5:].strip())
                    if "result" in data or "error" in data:
                        return data
            raise McpError("SSE_NO_RESULT")
        return resp.json()

    def _ensure_session(self) -> None:
        if self._session is None:
            self._rpc("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                     "clientInfo": {"name": "beauty-ax-video", "version": "0.3"}})
            self._rpc("notifications/initialized", notify=True)

    def call_tool(self, name: str, arguments: dict) -> dict:
        self._ensure_session()
        result = self._rpc("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError"):
            raise McpError("TOOL_ERROR")
        data = result.get("structuredContent")
        if data is None:
            texts = [c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"]
            try:
                data = json.loads(texts[0]) if texts else {}
            except json.JSONDecodeError as exc:
                raise McpError("TOOL_OUTPUT_NOT_JSON") from exc
        return data


class HiggsfieldVideo:
    def __init__(self, mcp: HiggsfieldMcp | None = None, *, download_client: httpx.Client | None = None,
                 download_dir: str | Path | None = None, status_attempts: int = 2, captions: bool = False,
                 voice: str | None = DEFAULT_VOICE, voice_engine: str = DEFAULT_ENGINE, music: bool = True,
                 poll_wait: float = 0, poll_interval: float = 20, sleep: Callable[[float], None] = time.sleep,
                 resolution: str = "720p", split_at: int | None = 10, check_start_image: bool = True,
                 chain: bool = True, chain_wait: float = 900, measure_credits: bool = False,
                 approved_production: bool = False):
        if resolution not in SIZES:
            raise ValueError(f"해상도는 {sorted(SIZES)} 중 하나")
        self.mcp = mcp or HiggsfieldMcp()
        self.download_client = download_client or self.mcp.client
        self.download_dir = Path(download_dir or Path(tempfile.gettempdir()) / "beauty-videos")
        self.status_attempts = status_attempts
        self._submitted: dict[str, VideoResult] = {}
        self._estimated: dict[str, int] = {}
        self._scripts: dict = {}
        self._overlays = {}
        self._voices: dict[str, list[tuple[int | None, str]]] = {}  # op → [(컷 시작, 음성 job)], 음악은 (None, job)
        # 기본은 자막 대신 여성 내레이션(팀 결정 12/28). captions=True면 컷별 자막을 화면에 넣는다.
        self.captions = captions
        self.voice = voice
        self.voice_engine = voice_engine
        self.music = music  # 내레이션과 함께 처음부터 깔리는 배경음악(약 3크레딧)
        # True면 승인 대본의 제작 조건 태그가 이 서비스 설정(음성·엔진·음악·자막)과 같을 때만 제출한다.
        self.approved_production = approved_production
        # 그래프 poll_video는 대기 없이 최대 3번 조회한다(MAX_POLLS). 실제 생성은 5~6분 걸리므로
        # 실연동에서는 poll_wait(예: 600초)를 주어 한 번의 조회 안에서 poll_interval마다 다시 확인한다.
        # 조회 전용이라 이 대기 중에도 새 생성 요청은 보내지 않는다.
        self.poll_wait, self.poll_interval, self._sleep = poll_wait, poll_interval, sleep
        # 길게 한 번에 만들면 뒤쪽에서 얼굴·배경이 바뀐다. split_at초(컷 경계)에서 나눠 두 번 생성해 잇는다.
        self.resolution, self.split_at, self.check_start_image = resolution, split_at, check_start_image
        self._warnings: dict[str, list[str]] = {}
        self._splits: dict[str, list[float]] = {}
        self._finals: dict[str, dict] = {}   # 최종본 검사 기준(기대 크기·길이·비교 구간·내레이션 일정)
        # 이어 받기(chain): 나눠 생성할 때 뒷부분을 앞부분 마지막 프레임에서 시작한다. 두 부분이 같은 사진에서
        # 시작하면 연결 지점에서 자세·손·표정이 처음 사진으로 튄다. 앞부분이 끝나야 뒷부분을 보내므로
        # 생성 시간이 약 2배다. 이어 받기는 제출(submit_video) 안에서 끝낸다(_chain, 최대 chain_wait초 대기):
        # 상태 조회는 조회만 하고, 작업 ID('앞+뒤')는 제출 결과부터 바뀌지 않으며, 따로 기억할 상태가 없다.
        self.chain, self.chain_wait = chain, chain_wait
        # 실제 사용 크레딧(measure_credits): 첫 지출(음성) 직전에 거래 내역의 가장 최근 시각을 기억해 두고,
        # 완료 때 그 뒤에 생긴 지출을 합한다. 서버 시각끼리 비교해 PC 시계 차이가 없다. 거래 내역에 작업 ID가
        # 없으므로 실행 중 같은 계정에서 다른 생성을 하지 않아야 한다. 못 재면 추정치 대신 None(그래프가 수동 확인).
        self.measure_credits = measure_credits
        self._spend_marks: dict[str, str | None] = {}

    def build_params(self, request: VideoRequest) -> dict[str, Any]:
        script = request.approved_script.script
        check_production(script.provider_model, script.duration_seconds, script.aspect_ratio)
        fixed = MODELS[script.provider_model][2]
        if request.reference_image_url is None:
            raise ValueError("image-to-video에는 승인된 첫 장면 이미지 필요")
        medias = [{"role": "start_image", "value": media_id(request.reference_image_url)}]
        self._end_card_image(request)  # 승인 이미지인지 제출 전에 확인
        params = {"model": script.provider_model, "prompt": script.video_prompt,
                  "duration": script.duration_seconds, "aspect_ratio": script.aspect_ratio, **fixed,
                  "resolution": self.resolution, "medias": medias}
        # HITL 2에서 승인한 제품 요소(element:<UUID>, Higgsfield에 실제 제품 사진으로 등록한 prop)를 넘겨
        # 모든 장면에서 제품 모양·색·라벨이 같게 한다. Kling 4.0은 최대 7개.
        elements = [i.image_id.split(":", 1)[1] for i in request.verified_images if i.image_id.startswith("element:")]
        if elements:
            if len(elements) > 7 or not all(re.fullmatch(UUID, e) for e in elements):
                raise ValueError("제품 요소는 Higgsfield 요소 ID(UUID) 7개 이하만 가능")
            params["kling_element_ids"] = elements
        return params

    def build_parts(self, request: VideoRequest) -> list[dict[str, Any]]:
        """생성 요청 목록. split_at이 컷 경계면 [앞부분, 뒷부분] 두 개, 아니면 하나.
        두 부분 모두 같은 시작 이미지·제품 요소·고정 문구를 쓴다(이어 붙였을 때 같은 사람·제품·배경)."""
        params = self.build_params(request)
        script = request.approved_script.script
        bounds, t = [], 0
        for scene in script.scenes:
            t += scene.seconds
            bounds.append(t)
        if not self.split_at or self.split_at not in bounds[:-1]:
            return [params]
        from app.creative.service import LOOK, NATURAL
        # 앞머리(화면 느낌·고정 규칙: 첫 컷 표시 전)와 꼬리(촬영 기준·금지 목록)는 두 부분 모두에 붙인다.
        prompt = script.video_prompt
        head_end, tail_at = prompt.find("[0-"), prompt.find(NATURAL)
        head = prompt[:head_end].strip() if head_end > 0 else LOOK + "."
        tail = prompt[tail_at:] if tail_at >= 0 else ""
        parts = []
        for a, b in ((0, self.split_at), (self.split_at, script.duration_seconds)):
            segs, t = [head], 0
            for scene in script.scenes:
                if a <= t < b:
                    text = scene.video_prompt.strip().removeprefix(LOOK + ".").strip()
                    segs.append(f"[{t - a}-{t - a + scene.seconds}s] {text}")
                t += scene.seconds
            parts.append({**params, "prompt": " ".join(segs + [tail]).strip(), "duration": b - a})
        return parts

    def _start_image_warnings(self, request: VideoRequest, packshot_bytes: bytes | None) -> list[str]:
        """시작 이미지가 9:16·1080x1920 이상인지 확인(아니면 ValueError, 비용 전). 배경색 차이는 경고로 돌려준다."""
        tools()  # Pillow 없으면 ValueError로 멈춘다
        from io import BytesIO
        from PIL import Image
        with Image.open(BytesIO(self._fetch_image(request.reference_image_url))) as im:
            width, height = im.size
            portrait = im.convert("RGB")
            start_color = edge_color(portrait)
        if abs(width * 16 - height * 9) > 0.01 * height * 9 or width < START_MIN[0] or height < START_MIN[1]:
            raise ValueError(f"시작 이미지는 9:16, {START_MIN[0]}x{START_MIN[1]} 이상이어야 함(현재 {width}x{height})")
        from app.video.model_reference import start_frame
        expected = start_frame()
        if portrait.size != expected.size or portrait.tobytes() != expected.tobytes():
            raise ValueError("고정 모델과 다른 시작 이미지입니다. output/model-start.png 원본을 승인하세요.")
        if packshot_bytes is None:
            return []
        with Image.open(BytesIO(packshot_bytes)) as im:
            pack_color = edge_color(im.convert("RGB"))
        gap = max(abs(a - b) for a, b in zip(start_color, pack_color))
        if gap > COLOR_GAP:
            return [f"모델 사진 배경색 {start_color}과 제품 사진 배경색 {pack_color} 차이 큼: "
                    "마지막 제품 화면에서 색이 튈 수 있음(모델 사진 배경을 제품 톤으로 준비)"]
        return []

    def _end_card_image(self, request: VideoRequest):
        """마지막 컷 설명의 [end_card:packshot:…]가 가리키는 HITL 2 승인 제품 사진. 없으면 None."""
        end = END_CARD.search(request.approved_script.script.scenes[-1].description)
        if not end:
            return None
        image = next((i for i in request.verified_images if i.image_id == end[1]), None)
        if image is None or str(image.image_url) == str(request.reference_image_url):
            raise ValueError("마지막 장면 제품 사진이 승인 이미지에 없음")
        return image

    def _fetch_image(self, url) -> bytes:
        if not str(url).startswith("https://"):
            raise ValueError("제품 사진은 https 주소만 허용")
        with self.download_client.stream("GET", str(url), timeout=60) as resp:
            if resp.status_code != 200:
                raise ValueError(f"제품 사진 다운로드 실패 HTTP {resp.status_code}")
            data = b""
            for chunk in resp.iter_bytes():
                data += chunk
                if len(data) > MAX_IMAGE_BYTES:
                    raise ValueError("제품 사진이 너무 큼")
        return data

    def submit_video(self, request: VideoRequest) -> VideoResult:
        """HITL 3 승인 요청(VideoRequest 검증 통과)만 받는다. 한 번만 보내고 재시도하지 않는다."""
        if request.operation_id in self._submitted:
            return self._submitted[request.operation_id]
        if self.approved_production:
            expected = Production(self.voice, self.voice_engine, self.music, self.captions).tag()
            if approved_tag(request.approved_script.script.scenes[-1].description) != expected:
                # 사람이 승인한 제작 조건과 다르다: 음성·영상 요청 전에 멈춘다(조건 변경은 HITL 3 재승인).
                self._submitted[request.operation_id] = VideoResult(
                    operation_id=request.operation_id, video_version=request.video_version,
                    status="FAILED", error_code="PRODUCTION_NOT_APPROVED")
                return self._submitted[request.operation_id]
        parts = self.build_parts(request)
        if len(parts) > 1:
            tools()  # 이어 붙이기에 ffmpeg 필요: 없으면 비용 전에 멈춘다
        # 합성 준비는 제출 전에 끝낸다. 도구·자료가 없으면 비용을 쓰기 전에 멈춘다.
        layers = []
        script = request.approved_script.script
        size = SIZES[self.resolution]
        scale = size[0] / WIDTH   # 1080p면 1.5: 레이어를 출력 크기로 직접 만든다
        packshot = self._end_card_image(request)
        pack_bytes = self._fetch_image(packshot.image_url) if packshot else None
        warnings = self._start_image_warnings(request, pack_bytes) if self.check_start_image else []
        if packshot:
            start, end = script.duration_seconds - END_CARD_SECONDS, script.duration_seconds + 1
            layers.append((*end_card_layer(pack_bytes, start, end, scale), END_FADE))
            text = END_TEXT.search(script.scenes[-1].description)
            if text:
                from io import BytesIO
                from PIL import Image
                with Image.open(BytesIO(pack_bytes)) as im:
                    background = edge_color(im.convert("RGB"))
                layers += end_text_layers(text[1].strip(), text[2].strip(), tools()[1], start, end, background,
                                          scale)
                if not fits(text[1].strip(), tools()[1], 34):
                    warnings.append("엔드카드 제품명이 두 줄을 넘어 일부가 잘림: 짧은 표기 필요")
        card = prepare_comparison(request, self.download_dir, scale)
        if card:
            layers.append(card)
        if self.captions:
            layers += caption_layers(request.approved_script.script, tools()[1],
                                     busy=COMPARISON_WINDOW if card else None, scale=scale)
        if layers:
            self._overlays[request.operation_id] = (tools()[0], layers, size)
        self._finals[request.operation_id] = {
            "size": size if layers else None, "duration": float(script.duration_seconds),
            "comparison": COMPARISON_WINDOW if card else None, "voice": bool(self.voice), "narration": []}
        self._estimated[request.operation_id] = request.approved_script.script.estimated_credits
        self._scripts[request.operation_id] = script
        if self.measure_credits:
            self._spend_marks[request.operation_id] = self._spend_mark()
        if self.voice:
            tools()  # 합성 도구가 없으면 음성 비용도 쓰기 전에 멈춘다
            lines = narration_lines(script)
            # 음성(줄당 약 0.2크레딧)을 영상보다 먼저 보낸다. 실패하면 영상은 보내지 않는다. 재시도 없음.
            self._submitted[request.operation_id] = VideoResult(
                operation_id=request.operation_id, video_version=request.video_version,
                status="FAILED", error_code="VOICE_SUBMIT_FAILED")
            jobs = []
            asks = [(start, tts_params(text, self.voice, self.voice_engine)) for start, text in lines]
            if self.music:
                asks.append((None, music_params(script.duration_seconds)))
            for start, audio in asks:   # 영상 요청(parts)과 다른 이름: 예전엔 덮어써 음악 요청이 영상으로 갔다
                try:
                    data = self.mcp.call_tool("generate_audio", {"params": audio})
                    job = data["results"][0]["id"]
                except (McpError, httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
                    return self._submitted[request.operation_id]
                jobs.append((start, job))
            self._voices[request.operation_id] = jobs

        def unknown(code: str) -> VideoResult:
            return VideoResult(operation_id=request.operation_id, video_version=request.video_version,
                               status="UNKNOWN", error_code=code)
        self._warnings[request.operation_id] = warnings
        # 컷 경계(계획된 장면 전환)는 품질 검사에서 끊김으로 치지 않는다. 나눠 생성한 연결 지점도 여기 포함된다.
        bounds, t = [], 0
        for scene in script.scenes[:-1]:
            t += scene.seconds
            bounds.append(float(t))
        self._splits[request.operation_id] = bounds
        # 응답 유실 시 같은 작업을 다시 제출하지 않는다. 나눠 생성할 때 뒷부분 제출이 불확실하면
        # 앞부분 비용은 이미 쓴 것이므로 UNKNOWN으로 넘기고 운영자가 확인한다.
        self._submitted[request.operation_id] = unknown("SUBMISSION_UNKNOWN")
        task_ids = []
        second = parts[1] if self.chain and len(parts) > 1 else None
        if second:
            parts = parts[:1]   # 뒷부분은 앞부분이 끝난 뒤 그 마지막 프레임으로 보낸다(_chain)
        for part in parts:
            try:
                data = self.mcp.call_tool("generate_video", {"params": part})
            except McpError as exc:
                code = str(exc)
                if not task_ids and (code.startswith("AUTH_") or code.startswith("RPC_ERROR")):
                    # 서버가 요청을 받기 전에 거절: 생성되지 않음
                    self._submitted[request.operation_id] = VideoResult(
                        operation_id=request.operation_id, video_version=request.video_version,
                        status="FAILED", error_code=f"SUBMIT_REJECTED_{code.split()[0]}")
                    return self._submitted[request.operation_id]
                return unknown("SPLIT_SUBMIT_PARTIAL" if task_ids else "SUBMISSION_UNKNOWN")
            except (httpx.HTTPError, ValueError):
                return unknown("SPLIT_SUBMIT_PARTIAL" if task_ids else "SUBMISSION_UNKNOWN")
            results = data.get("results") if isinstance(data, dict) else None
            task_id = results[0].get("id") if isinstance(results, list) and len(results) == 1 else None
            if not isinstance(task_id, str) or not task_id.strip() or "+" in task_id:
                return unknown("SPLIT_SUBMIT_PARTIAL" if task_ids else "SUBMISSION_UNKNOWN")
            task_ids.append(task_id)
        if second:
            result = self._chain(request, task_ids[0], second)
        else:
            result = VideoResult(operation_id=request.operation_id, video_version=request.video_version,
                                 provider_task_id="+".join(task_ids), status="PROCESSING", used_credits=0)
        self._submitted[request.operation_id] = result
        return result

    def get_video_status(self, operation_id: str, provider_task_id: str, video_version: int) -> VideoResult:
        """조회 전용. poll_wait 동안 PROCESSING이면 poll_interval마다 다시 조회한다(새 생성 없음)."""
        waited = 0.0
        while True:
            result = self._status_once(operation_id, provider_task_id, video_version)
            if result.status != "PROCESSING" or waited >= self.poll_wait:
                return result
            self._sleep(self.poll_interval)
            waited += self.poll_interval

    def _status_once(self, operation_id: str, provider_task_id: str, video_version: int) -> VideoResult:
        """조회 전용. 새 영상을 만들지 않는다. 완료되면 임시 파일로 내려받아 해시를 계산한다."""
        def result(status: str, **kw) -> VideoResult:
            return VideoResult(operation_id=operation_id, video_version=video_version,
                               provider_task_id=provider_task_id, status=status, **kw)
        tasks = provider_task_id.split("+")   # 나눠 생성했으면 'id1+id2'
        urls = []
        for task in tasks:
            got = self._task(task)
            if isinstance(got, tuple):
                return result(got[0], **got[1])
            urls.append(got)
        voices = self._voice_urls(operation_id)
        if voices == "PROCESSING":
            return result("PROCESSING", used_credits=0)  # 영상은 끝났고 음성 대기
        if voices == "FAILED":
            return result("UNKNOWN", error_code="VOICE_FAILED")
        try:
            if len(urls) == 1:
                path, sha = self._download(operation_id, urls[0])
            else:
                pieces = [self._download(f"{operation_id}-part{i}", u)[0] for i, u in enumerate(urls, 1)]
                path = pieces[0].with_name(re.sub(r"[^A-Za-z0-9_-]", "_", operation_id) + ".mp4")
                sha = concat(tools()[0], pieces, path)
                for piece in pieces:
                    piece.unlink(missing_ok=True)
            report = self._quality(operation_id, path)
            if operation_id in self._overlays:
                sha = render(path, *self._overlays[operation_id])
            if voices:
                sha = self._narrate(path, voices, operation_id)
            self._final_quality(operation_id, path, report)
            jobs = self._voices.get(operation_id, [])
            self._add_report(path, {"jobs": {"video": tasks, "narration": [j for s, j in jobs if s is not None],
                                             "music": [j for s, j in jobs if s is None]},
                                    "production": approved_tag(self._scripts[operation_id].scenes[-1].description)
                                    if operation_id in self._scripts else None})
            used = self._estimated.get(operation_id)
            if self.measure_credits:
                spent = self._spent(operation_id)
                used = spent["total"] if spent else None
                self._add_report(path, {"credits": spent or {"error": "거래 내역으로 확인하지 못함"}})
        except subprocess.SubprocessError:
            return result("UNKNOWN", error_code="OVERLAY_RENDER_FAILED")
        except (httpx.HTTPError, OSError, ValueError):
            return result("UNKNOWN", error_code="DOWNLOAD_FAILED")
        return result("COMPLETED", artifact_ref=str(path), video_sha256=sha, used_credits=used)

    def _task(self, task: str):
        """생성 작업 하나 조회. 끝났으면 영상 주소(str), 아니면 (상태, VideoResult 추가 값)."""
        data = None
        for _ in range(self.status_attempts):
            try:
                data = self.mcp.call_tool("job_status", {"jobId": task})
                break
            except (McpError, httpx.HTTPError, ValueError):
                continue
        if not isinstance(data, dict):
            return "UNKNOWN", {"error_code": "STATUS_UNAVAILABLE"}
        item = data.get("generation") or data.get("job") or data
        if (item.get("id") or item.get("jobId")) != task:
            return "UNKNOWN", {"error_code": "STATUS_ID_MISMATCH"}
        status = str(item.get("status", "")).lower()
        if status in RUNNING:
            return "PROCESSING", {"used_credits": 0}
        if status in FAILED:
            # 확정 실패: 원인 기록. 환급을 가정하지 않으므로 비용은 0이 아니라 '모름'(None)으로 둔다.
            return "FAILED", {"error_code": f"PROVIDER_{status.upper()}"}
        if status not in DONE:
            return "UNKNOWN", {"error_code": "STATUS_UNRECOGNIZED"}
        results = item.get("results") or {}
        url = results.get("rawUrl") or results.get("url") if isinstance(results, dict) else None
        if not isinstance(url, str) or not re.fullmatch(r"https://\S+", url):
            return "UNKNOWN", {"error_code": "VIDEO_URL_MISSING"}
        return url

    def _chain(self, request: VideoRequest, first: str, params: dict[str, Any]) -> VideoResult:
        """제출 단계 안의 이어 받기. 앞부분이 끝날 때까지 기다렸다가 마지막 프레임을 올려 뒷부분을 한 번만 보낸다.
        HITL 3에서 승인한 같은 작업의 나머지 절반이다. 뒷부분 제출이 불확실하면 다시 보내지 않는다(운영자 확인)."""
        op = request.operation_id

        def result(status: str, task_id: str = first, **kw) -> VideoResult:
            return VideoResult(operation_id=op, video_version=request.video_version,
                               provider_task_id=task_id, status=status, **kw)
        waited = 0.0
        while True:   # 조회만 한다. 일시적인 조회 실패도 대기 시간 안에서 다시 본다.
            got = self._task(first)
            if not isinstance(got, tuple) or got[0] not in ("PROCESSING", "UNKNOWN") or waited >= self.chain_wait:
                break
            self._sleep(self.poll_interval)
            waited += self.poll_interval
        if isinstance(got, tuple):
            status, extra = got
            if status == "FAILED":   # 앞부분 확정 실패: 뒷부분은 보내지 않는다
                return result("FAILED", **extra)
            return result("UNKNOWN", error_code="CHAIN_FIRST_TIMEOUT" if status == "PROCESSING"
                          else extra.get("error_code", "CHAIN_FIRST_UNKNOWN"))
        start = None
        for _ in range(2):   # 여기까지는 뒷부분 비용이 없어 한 번 더 시도할 수 있다.
            try:
                path, _ = self._download(f"{op}-part1", got)
                try:
                    frame = last_frame(tools()[0], path)
                finally:
                    path.unlink(missing_ok=True)
                start = self._upload_image(frame, re.sub(r"[^A-Za-z0-9_-]", "_", op) + "-seam.png")
                break
            except (McpError, httpx.HTTPError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
                continue
        if start is None:
            return result("UNKNOWN", error_code="CHAIN_FRAME_FAILED")
        params = {**params, "medias": [{"role": "start_image", "value": start}]
                  + [m for m in params["medias"] if m.get("role") != "start_image"]}
        try:
            data = self.mcp.call_tool("generate_video", {"params": params})
        except McpError as exc:
            if str(exc).startswith(("AUTH_", "RPC_ERROR")):   # 서버가 받기 전에 거절: 뒷부분은 생성 안 됨
                return result("UNKNOWN", error_code="SPLIT_SECOND_REJECTED")
            return result("UNKNOWN", error_code="SPLIT_SUBMIT_PARTIAL")
        except (httpx.HTTPError, ValueError):
            return result("UNKNOWN", error_code="SPLIT_SUBMIT_PARTIAL")
        results = data.get("results") if isinstance(data, dict) else None
        second = results[0].get("id") if isinstance(results, list) and len(results) == 1 else None
        if not isinstance(second, str) or not second.strip() or "+" in second:
            return result("UNKNOWN", error_code="SPLIT_SUBMIT_PARTIAL")
        return result("PROCESSING", task_id=f"{first}+{second}", used_credits=0)

    def _upload_image(self, data: bytes, filename: str) -> str:
        """Higgsfield 업로드(media_upload → PUT → media_confirm). 생성이 아니라 비용 없음. 업로드 ID를 돌려준다."""
        reply = self.mcp.call_tool("media_upload", {"filename": filename})

        def find(node):
            if isinstance(node, dict):
                if "upload_url" in node:
                    return node
                node = list(node.values())
            if isinstance(node, list):
                for child in node:
                    hit = find(child)
                    if hit:
                        return hit
            return None
        item = find(reply) or {}
        url, media = item.get("upload_url"), item.get("media_id") or item.get("id")
        if not isinstance(url, str) or not url.startswith("https://") or not isinstance(media, str) or not media:
            raise ValueError("업로드 주소를 받지 못함")
        resp = self.download_client.put(url, content=data, headers={"content-type": "image/png"}, timeout=60)
        if resp.status_code != 200:   # 업로드 주소에는 인증 헤더를 보내지 않는다
            raise ValueError(f"업로드 실패 HTTP {resp.status_code}")
        self.mcp.call_tool("media_confirm", {"type": "image", "media_id": media})
        return media

    def _quality(self, operation_id: str, path: Path) -> dict:
        """원본 자동 품질 검사 결과를 영상 옆 .qa.json으로 남긴다(HITL 4 참고용). 검사 실패는 무시한다."""
        extra = self._warnings.get(operation_id, [])
        try:
            report = quality_check(tools()[0], path, self._splits.get(operation_id, []), extra)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            report = {"warnings": extra + [f"자동 품질 검사 못 함: {type(exc).__name__}"],
                      "recommend_regenerate": bool(extra)}
        write_report(path, report)
        return report

    def _final_quality(self, operation_id: str, path: Path, report: dict) -> None:
        """합성·내레이션 후 최종본 검사. 원본 문제(재생성 권장)와 따로 final_warnings(재편집으로 고칠 문제)에 남긴다."""
        spec = self._finals.get(operation_id)
        if not spec:
            return
        layers = self._overlays.get(operation_id, (None, []))[1]
        try:
            final = final_check(tools()[0], path, size=spec["size"], duration=spec["duration"], layers=layers,
                                narration=spec["narration"], voice=spec["voice"], comparison=spec["comparison"])
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            final = [f"최종본 검사 못 함: {type(exc).__name__}"]
        report = {**report, "final_warnings": final, "final_ok": not final}
        write_report(path, report)

    @staticmethod
    def _add_report(path: Path, extra: dict) -> None:
        out = path.with_suffix(".qa.json")
        try:
            report = json.loads(out.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            report = {}
        write_report(path, {**report, **extra})

    def _transactions(self, cursor: int | None = None) -> tuple[list[dict], int | None]:
        args: dict[str, Any] = {"size": 100}
        if cursor is not None:
            args["cursor"] = cursor
        data = self.mcp.call_tool("transactions", args)
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise ValueError("거래 내역 형식 오류")
        nxt = data.get("next_cursor")
        return [i for i in items if isinstance(i, dict)], nxt if isinstance(nxt, int) else None

    def _spend_mark(self) -> str | None:
        """지출 전 기준점: 가장 최근 거래 시각. 거래가 하나도 없으면 ''. 조회 실패는 None(나중에 측정 안 함)."""
        try:
            items, _ = self._transactions()
        except (McpError, httpx.HTTPError, ValueError):
            return None
        return str(items[0].get("created_at") or "") if items else ""

    def _spent(self, operation_id: str) -> dict | None:
        """기준점 뒤 거래를 합한다. total(used_credits)은 영상+음성·음악 올림값, video·other는 항목별. 못 재면 None.
        HITL 3에서 승인한 예상 크레딧이 음성·음악을 포함하므로 실측도 같은 범위로 비교한다."""
        mark = self._spend_marks.get(operation_id)
        if mark is None:
            return None

        def when(item):
            return datetime.fromisoformat(str(item.get("created_at", "")).replace("Z", "+00:00"))
        try:
            since = when({"created_at": mark}) if mark else None
            new, cursor = [], None
            for _ in range(5):   # 100건씩 최대 500건
                items, cursor = self._transactions(cursor)
                fresh = [i for i in items if since is None or when(i) > since]
                new += fresh
                if len(fresh) < len(items) or cursor is None:
                    break
            else:
                return None   # 기준점까지 못 내려감: 합계를 믿을 수 없다
            video = -sum(float(i.get("credits") or 0) for i in new if "kling" in str(i.get("display_name", "")).lower())
            other = -sum(float(i.get("credits") or 0) for i in new if "kling" not in str(i.get("display_name", "")).lower())
        except (McpError, httpx.HTTPError, ValueError, TypeError):
            return None
        if video <= 0:
            return None   # 완료됐는데 영상 지출이 없다: 아직 반영 전이거나 이름이 달라 확인 불가
        return {"total": math.ceil(round(video + other, 2)), "total_exact": round(video + other, 2),
                "video": math.ceil(round(video, 2)),
                "video_exact": round(video, 2), "other": round(other, 2),
                "items": [{k: i.get(k) for k in ("display_name", "credits", "action", "created_at")} for i in new],
                "basis": "Higgsfield transactions after submit",
                # 거래 내역에는 작업 ID가 없다. 제출 직전 기준점 이후 시간 구간 합계라 다른 생성이 섞이면 틀린다.
                "attribution": "time_window_not_job_id"}

    def _voice_urls(self, operation_id: str):
        """음성 job들의 결과 주소 [(컷 시작, url)]. 아직이면 'PROCESSING', 실패면 'FAILED', 음성 없음이면 []."""
        urls = []
        for start, job in self._voices.get(operation_id, []):
            try:
                data = self.mcp.call_tool("job_status", {"jobId": job})
            except (McpError, httpx.HTTPError, ValueError):
                return "PROCESSING"
            item = data.get("generation") or data.get("job") or data
            status = str(item.get("status", "")).lower()
            if status in FAILED:
                return "FAILED"
            if status not in DONE:
                return "PROCESSING"
            res = item.get("results") or {}
            url = (res.get("rawUrl") or res.get("url")) if isinstance(res, dict) else None
            if not isinstance(url, str) or not url.startswith("https://"):
                return "FAILED"
            urls.append((start, url))
        return urls

    def _narrate(self, path: Path, voices: list[tuple[int, str]], operation_id: str = "") -> str:
        ffmpeg = tools()[0]
        work = path.with_suffix(".voice")
        work.mkdir(exist_ok=True)
        clips, lengths, starts, music = [], [], [], None
        for i, (start, url) in enumerate(voices):
            raw, clip = work / f"{i}.src", work / f"{i}.wav"
            with self.download_client.stream("GET", url, timeout=60) as resp:
                resp.raise_for_status()
                raw.write_bytes(resp.read())
            if start is None:
                music = raw
                continue
            lengths.append(prepare_clip(ffmpeg, raw, clip))
            clips.append(clip)
            starts.append(start)
        duration = self._duration(ffmpeg, path)
        at = schedule(starts, lengths, duration)
        if operation_id in self._finals:
            nexts = starts[1:] + [duration]
            self._finals[operation_id]["narration"] = list(zip(starts, at, lengths, nexts))
        sha = mix(path, ffmpeg, list(zip(clips, at)), music=music, duration=duration)
        for f in work.iterdir():
            f.unlink()
        work.rmdir()
        return sha

    @staticmethod
    def _duration(ffmpeg: str, path: Path) -> float:
        err = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path)], capture_output=True, text=True,
                             timeout=60).stderr
        h, m, s = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err).groups()
        return int(h) * 3600 + int(m) * 60 + float(s)

    def discard_artifact(self, artifact_ref: str) -> bool:
        """HITL 4 거절 시 임시 영상 정리. 이 서비스의 임시 폴더 안 파일만 지운다. 비용 기록은 C가 유지."""
        path = Path(artifact_ref).resolve()
        root = self.download_dir.resolve()
        if root not in path.parents or path.suffix != ".mp4":
            raise ValueError("이 작업의 임시 영상이 아님")
        if not path.exists():
            return False
        path.unlink()
        return True

    def _download(self, operation_id: str, url: str) -> tuple[Path, str]:
        self.download_dir.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"[^A-Za-z0-9_-]", "_", operation_id) + ".mp4"
        path, part = self.download_dir / name, self.download_dir / (name + ".part")
        digest, size = hashlib.sha256(), 0
        try:
            with self.download_client.stream("GET", url) as resp:  # 영상 주소에는 인증 헤더를 보내지 않는다
                resp.raise_for_status()
                with open(part, "wb") as f:
                    for chunk in resp.iter_bytes():
                        size += len(chunk)
                        if size > MAX_VIDEO_BYTES:
                            raise ValueError("영상 크기 한도 초과")
                        digest.update(chunk)
                        f.write(chunk)
            if size == 0:
                raise ValueError("빈 영상")
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        part.replace(path)
        return path, digest.hexdigest()
