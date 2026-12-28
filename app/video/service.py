"""B 담당: HITL 3 승인 이후 Higgsfield MCP로 영상 생성 요청과 상태 조회. 최종 저장(Drive 등)은 C.

- 서버: https://mcp.higgsfield.ai/mcp (MCP Streamable HTTP, JSON-RPC). 도구 `generate_video`, `job_status`.
- 인증: OAuth 토큰 공급자 또는 HIGGSFIELD_MCP_TOKEN을 사용한다. 저장소·로그에 남기지 않는다.
- MCP `generate_video`에는 중복 방지 키가 없다. 그래서 제출은 재시도하지 않는다.
  응답을 못 받으면 생성 여부를 모르므로 UNKNOWN으로 넘기고 운영자가 기존 작업을 확인한다.
  같은 프로세스 안에서는 operation_id별 결과를 기억해 두 번 보내지 않는다(그래프 측 operation 장부와 이중 방지).
- 사용 크레딧은 응답에서 확인하지 못했다. used_credits는 승인된 대본의 예상 크레딧(추정치)이다.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from app.shared.schemas import VideoRequest, VideoResult
from app.video.comparison import COMPARISON_WINDOW, prepare_comparison
from app.video.overlay import caption_layers, render, tools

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


END_IMAGE = re.compile(r"\[end_image:(packshot:[^\]\s]+)\]")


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
                 download_dir: str | Path | None = None, status_attempts: int = 2, captions: bool = True):
        self.mcp = mcp or HiggsfieldMcp()
        self.download_client = download_client or self.mcp.client
        self.download_dir = Path(download_dir or Path(tempfile.gettempdir()) / "beauty-videos")
        self.status_attempts = status_attempts
        self._submitted: dict[str, VideoResult] = {}
        self._estimated: dict[str, int] = {}
        self._overlays = {}
        # 완료 영상에 컷별 자막과 'AI 생성 · 가상인물' 표시를 넣는다. 테스트 등에서만 끈다.
        self.captions = captions

    def build_params(self, request: VideoRequest) -> dict[str, Any]:
        script = request.approved_script.script
        check_production(script.provider_model, script.duration_seconds, script.aspect_ratio)
        fixed = MODELS[script.provider_model][2]
        if request.reference_image_url is None:
            raise ValueError("image-to-video에는 승인된 첫 장면 이미지 필요")
        medias = [{"role": "start_image", "value": str(request.reference_image_url)}]
        end = END_IMAGE.search(script.scenes[-1].description)
        if end:
            # HITL 2에서 승인한 실제 제품 사진만 마지막 프레임으로 쓴다(라벨을 AI가 다시 그리지 않게).
            image = next((i for i in request.verified_images if i.image_id == end[1]), None)
            if image is None or str(image.image_url) == str(request.reference_image_url):
                raise ValueError("마지막 프레임 제품 사진이 승인 이미지에 없음")
            medias.append({"role": "end_image", "value": str(image.image_url)})
        return {"model": script.provider_model, "prompt": script.video_prompt,
                "duration": script.duration_seconds, "aspect_ratio": script.aspect_ratio, **fixed,
                "medias": medias}

    def submit_video(self, request: VideoRequest) -> VideoResult:
        """HITL 3 승인 요청(VideoRequest 검증 통과)만 받는다. 한 번만 보내고 재시도하지 않는다."""
        if request.operation_id in self._submitted:
            return self._submitted[request.operation_id]
        params = self.build_params(request)
        # 합성 준비는 제출 전에 끝낸다. 도구·자료가 없으면 비용을 쓰기 전에 멈춘다.
        layers = []
        card = prepare_comparison(request, self.download_dir)
        if card:
            layers.append(card)
        if self.captions:
            layers += caption_layers(request.approved_script.script, tools()[1],
                                     busy=COMPARISON_WINDOW if card else None)
        if layers:
            self._overlays[request.operation_id] = (tools()[0], layers)
        self._estimated[request.operation_id] = request.approved_script.script.estimated_credits

        def unknown(code: str) -> VideoResult:
            return VideoResult(operation_id=request.operation_id, video_version=request.video_version,
                               status="UNKNOWN", error_code=code)
        # 응답 유실 시 같은 작업을 다시 제출하지 않는다.
        self._submitted[request.operation_id] = unknown("SUBMISSION_UNKNOWN")
        try:
            data = self.mcp.call_tool("generate_video", {"params": params})
        except McpError as exc:
            code = str(exc)
            if code.startswith("AUTH_") or code.startswith("RPC_ERROR"):
                # 서버가 요청을 받기 전에 거절: 생성되지 않음
                self._submitted[request.operation_id] = VideoResult(
                    operation_id=request.operation_id, video_version=request.video_version,
                    status="FAILED", error_code=f"SUBMIT_REJECTED_{code.split()[0]}")
                return self._submitted[request.operation_id]
            return unknown("SUBMISSION_UNKNOWN")
        except (httpx.HTTPError, ValueError):
            return unknown("SUBMISSION_UNKNOWN")
        results = data.get("results") if isinstance(data, dict) else None
        task_id = results[0].get("id") if isinstance(results, list) and len(results) == 1 else None
        if not isinstance(task_id, str) or not task_id.strip():
            return unknown("SUBMISSION_UNKNOWN")
        result = VideoResult(operation_id=request.operation_id, video_version=request.video_version,
                             provider_task_id=task_id, status="PROCESSING", used_credits=0)
        self._submitted[request.operation_id] = result
        return result

    def get_video_status(self, operation_id: str, provider_task_id: str, video_version: int) -> VideoResult:
        """조회 전용. 새 영상을 만들지 않는다. 완료되면 임시 파일로 내려받아 해시를 계산한다."""
        def result(status: str, **kw) -> VideoResult:
            return VideoResult(operation_id=operation_id, video_version=video_version,
                               provider_task_id=provider_task_id, status=status, **kw)
        data = None
        for _ in range(self.status_attempts):
            try:
                data = self.mcp.call_tool("job_status", {"jobId": provider_task_id})
                break
            except (McpError, httpx.HTTPError, ValueError):
                continue
        if not isinstance(data, dict):
            return result("UNKNOWN", error_code="STATUS_UNAVAILABLE")
        item = data.get("generation") or data.get("job") or data
        if (item.get("id") or item.get("jobId")) != provider_task_id:
            return result("UNKNOWN", error_code="STATUS_ID_MISMATCH")
        status = str(item.get("status", "")).lower()
        if status in RUNNING:
            return result("PROCESSING", used_credits=0)
        if status in FAILED:
            # 확정 실패: 원인 기록. 환급을 가정하지 않으므로 비용은 0이 아니라 '모름'(None)으로 둔다.
            return result("FAILED", error_code=f"PROVIDER_{status.upper()}")
        if status not in DONE:
            return result("UNKNOWN", error_code="STATUS_UNRECOGNIZED")
        results = item.get("results") or {}
        url = results.get("rawUrl") or results.get("url") if isinstance(results, dict) else None
        if not isinstance(url, str) or not re.fullmatch(r"https://\S+", url):
            return result("UNKNOWN", error_code="VIDEO_URL_MISSING")
        try:
            path, sha = self._download(operation_id, url)
            if operation_id in self._overlays:
                sha = render(path, *self._overlays[operation_id])
        except subprocess.SubprocessError:
            return result("UNKNOWN", error_code="OVERLAY_RENDER_FAILED")
        except (httpx.HTTPError, OSError, ValueError):
            return result("UNKNOWN", error_code="DOWNLOAD_FAILED")
        return result("COMPLETED", artifact_ref=str(path), video_sha256=sha,
                      used_credits=self._estimated.get(operation_id))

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
