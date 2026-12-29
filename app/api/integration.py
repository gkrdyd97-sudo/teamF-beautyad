"""Explicit local integration entry point. Import/preflight never makes network calls.

Default API stays Mock. Start only after account, cost and input-rights approval.
"""
import argparse
import importlib.util
import json
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path

from app.api.app import create_app
from app.integrations.disabled import DisabledPublication
from app.orchestration.integration import assemble


def preflight(*, product_id=None):
    """Configuration checks only, not evidence of provider access or usage rights."""
    errors = []
    for name, expected in (("ENABLE_LIVE_WORKFLOW", "approved-test-only"),
                           ("LIVE_INPUT_RIGHTS", "confirmed-for-ai-test"),
                           ("LIVE_ACCOUNT_EXCLUSIVE", "confirmed")):
        if os.environ.get(name) != expected:
            errors.append(name + "에 명시적인 시험 승인이 필요합니다")
    for name in ("OPENAI_API_KEY", "LOCAL_TRIGGER_TOKEN", "LOCAL_APPROVER_TOKEN"):
        value = os.environ.get(name, "")
        if not value or value.startswith("replace-with-"):
            errors.append(name + " 미설정")
    if os.environ.get("LOCAL_TRIGGER_TOKEN") == os.environ.get("LOCAL_APPROVER_TOKEN"):
        errors.append("trigger/approver 토큰을 분리하세요")
    if not os.environ.get("LOCAL_APPROVER_ID", "").strip():
        errors.append("LOCAL_APPROVER_ID 필요")
    if not os.environ.get("HIGGSFIELD_MCP_TOKEN") and importlib.util.find_spec("keyring") is None:
        errors.append("HIGGSFIELD_MCP_TOKEN 또는 keyring OAuth 준비 필요")
    if os.environ.get("LIVE_AUDIO", "disabled") not in ("disabled", "enabled"):
        errors.append("LIVE_AUDIO는 disabled/enabled만 허용")
    if os.environ.get("LIVE_PUBLICATION", "disabled") not in ("disabled", "enabled"):
        errors.append("LIVE_PUBLICATION은 disabled/enabled만 허용")
    if os.environ.get("LIVE_PUBLICATION") == "enabled":
        if os.environ.get("ENABLE_EXTERNAL_WRITES") != "approved-test-only":
            errors.append("ENABLE_EXTERNAL_WRITES 별도 승인 필요")
        for name in ("GOOGLE_ACCESS_TOKEN", "GOOGLE_DRIVE_FOLDER_ID", "GOOGLE_SHEETS_ID",
                     "SLACK_BOT_TOKEN", "SLACK_TEST_CHANNEL_ID"):
            value = os.environ.get(name, "").strip()
            if not value or value.startswith("replace-with-"):
                errors.append(name + " 미설정")
        for name in ("GOOGLE_DRIVE_FOLDER_ID", "GOOGLE_SHEETS_ID", "SLACK_TEST_CHANNEL_ID"):
            value = os.environ.get(name, "").strip()
            if value and not re.fullmatch(r"[A-Za-z0-9_-]+", value):
                errors.append(name + "에는 전체 URL이 아니라 목적지 ID를 넣으세요")
    try:
        from app.video.teamf import registered_url
        registered_url()
    except (OSError, ValueError):
        errors.append("TEAMF_MODEL_URL 또는 output/teamf-model.url의 업로드 주소 필요")
    try:
        from app.video.overlay import tools
        from app.video.model_reference import PORTRAIT
        ffmpeg, font = tools()  # local dependency/font discovery only
        if not Path(ffmpeg).is_file() or not Path(font).is_file():
            errors.append("FFmpeg 실행 파일과 한글 폰트 파일 경로 확인 필요")
        if not PORTRAIT.is_file():
            errors.append("assets/model/model.png 원본 없음")
    except (ImportError, OSError, ValueError):
        errors.append("video 의존성, FFmpeg, 한글 폰트 준비 필요")
    root = Path(os.environ.get("TEAMF_COLLECTION_DIR", "data/collection/oliveyoung"))
    try:
        from app.collection.service import BeautyCollection
        BeautyCollection(root=root).collect_products(
            "oliveyoung", "https://www.oliveyoung.co.kr/store/main/getBestList.do", 1)
    except (OSError, ValueError, RuntimeError):
        errors.append("24시간 이내의 유효한 ranking.csv 필요(웹 접속은 수행하지 않음)")
    db = Path(os.environ.get("LIVE_WORKFLOW_DB", "artifacts/live/workflow.db")).resolve()
    cp = Path(os.environ.get("LIVE_CHECKPOINT_DB", "artifacts/live/checkpoints.db")).resolve()
    if db == cp:
        errors.append("업무 DB와 checkpoint DB 파일을 분리하세요")
    selected = product_id if product_id is not None else os.environ.get("LIVE_PRODUCT_ID", "").strip()
    product_check = None
    if selected:
        from app.api.readiness import check_product
        product_check = check_product(root, selected)
        errors.extend(product_check["errors"])
    return {"ready": not errors, "errors": errors, "network_calls": 0,
            "mode": "integration", "publication_enabled": os.environ.get("LIVE_PUBLICATION") == "enabled",
            "credit_usage_basis": "unverified", "audio_generation": os.environ.get("LIVE_AUDIO") == "enabled",
            "music_generation": False, "selected_product": product_check,
            "end_to_end_verified": False,
            "warnings": ["비용 확인 후 HITL4 재개는 별도 구현/검증이 필요합니다. ready는 전체 업무 완료를 뜻하지 않습니다"],
            "note": "설정 점검만 수행. 실제 권한·비용·결과 검증을 대신하지 않습니다."}


def build_workflow():
    report = preflight()
    if not report["ready"]:
        raise RuntimeError("통합 설정 점검 실패: " + "; ".join(report["errors"]))
    from app.collection.service import BeautyCollection
    from app.creative.service import AUDIO_CREDITS, BeautyCreative
    from app.integrations.service import ExternalPublication
    from app.video.oauth import access_token
    from app.video.narration import DEFAULT_VOICE
    from app.video.service import HiggsfieldMcp, HiggsfieldVideo
    from app.video.teamf import WithModel

    root = Path(os.environ.get("VIDEO_ARTIFACT_ROOT", "artifacts/video")).resolve()
    db = Path(os.environ.get("LIVE_WORKFLOW_DB", "artifacts/live/workflow.db")).resolve()
    cp = Path(os.environ.get("LIVE_CHECKPOINT_DB", "artifacts/live/checkpoints.db")).resolve()
    for directory in (root, db.parent, cp.parent):
        directory.mkdir(parents=True, exist_ok=True)
    publication = ExternalPublication.from_env() if report["publication_enabled"] else DisabledPublication()
    mcp = HiggsfieldMcp() if os.environ.get("HIGGSFIELD_MCP_TOKEN") else HiggsfieldMcp(token_provider=access_token)
    # LIVE_AUDIO=enabled means narration only; music was not requested.
    # Keep B's existing conservative AUDIO_CREDITS allowance in the approved script.
    # It is an estimate, not a claim of actual narration charges.
    audio = os.environ.get("LIVE_AUDIO") == "enabled"
    creative = BeautyCreative(audio_credits=AUDIO_CREDITS, credit_limit=50 + AUDIO_CREDITS) if audio else BeautyCreative()
    video = HiggsfieldVideo(mcp, download_dir=root, split_at=10, chain=True,
                            poll_wait=720, chain_wait=900, measure_credits=True,
                            voice=DEFAULT_VOICE if audio else None, music=False, captions=True)
    try:
        flow = assemble(collection=WithModel(BeautyCollection()), creative=creative, video=video,
                        publication=publication, authorization="approved-test-only",
                        db_path=str(db), checkpoint_path=str(cp), usage_basis="unverified",
                        poll_interval=2, poll_deadline=1800)
    except BaseException:
        mcp.client.close()
        if hasattr(publication, "close"):
            publication.close()
        raise
    return flow, video, publication


def create_integration_app():
    flow, video, publication = build_workflow()
    try:
        app = create_app(flow, background=True,
                         allow_publication=os.environ.get("LIVE_PUBLICATION") == "enabled",require_model=True)
    except BaseException:
        flow.close()
        video.mcp.client.close()
        if hasattr(publication, "close"):
            publication.close()
        raise
    original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app):
        try:
            async with original(app):
                yield
        finally:
            flow.close()
            video.mcp.client.close()
            if hasattr(publication, "close"):
                publication.close()
    app.router.lifespan_context = lifespan
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="설정만 확인(외부 호출 없음)")
    parser.add_argument("--product-id", help="--check에서 점검할 상품 ID(자동 선택/승인 아님)")
    args = parser.parse_args()
    if args.product_id and not args.check:
        parser.error("--product-id는 --check와 함께 사용하세요")
    if args.check:
        result = preflight(product_id=args.product_id)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        raise SystemExit(0 if result["ready"] else 1)
    import uvicorn
    # Single worker, no reload: B retains post-processing information in memory.
    uvicorn.run("app.api.integration:create_integration_app", factory=True, host="127.0.0.1", port=8020, workers=1)
