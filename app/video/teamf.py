"""Opt-in Team F wiring. No network calls on import, no automatic approval."""
import os
from datetime import datetime, timezone
from pathlib import Path

from app.creative.service import BeautyCreative
from app.orchestration.workflow import Workflow
from app.shared.schemas import Candidate
from app.video.oauth import access_token
from app.video.service import HiggsfieldMcp, HiggsfieldVideo, media_id

MODEL = "model:teamf"
CONFIG = Path(__file__).resolve().parents[2] / "output/teamf-model.url"


def registered_url():
    url = os.getenv("TEAMF_MODEL_URL") or CONFIG.read_text(encoding="utf-8").strip()
    if not url.startswith("https://"):
        raise ValueError("Team F 모델의 업로드 URL이 필요합니다.")
    media_id(url)
    return url


class WithModel:
    def __init__(self, collection):
        self.collection = collection
        self.url = registered_url()

    def collect_products(self, *args, **kwargs):
        return self.collection.collect_products(*args, **kwargs)

    def analyze_product(self, product, *, feedback=""):
        result = self.collection.analyze_product(product, feedback=feedback)
        data = Candidate.model_validate(result).model_dump()
        detail = data["detail"]
        detail["evidence"].append(dict(evidence_id=MODEL, source_url=self.url,
            source_type="manual", excerpt="고정 출연 모델 사진 (상품 효능 근거 아님)",
            locator="assets/model/model.png", captured_at=datetime.now(timezone.utc)))
        detail["images"].append(dict(image_id=MODEL, product_id=product.product_id,
            image_url=self.url, evidence_ids=[MODEL]))
        return Candidate.model_validate(data)


def team_video():
    """Team F 영상 기본값: 10초+10초 이어 받기, 실제 사용 크레딧 측정. 생성 시 네트워크 호출 없음."""
    return HiggsfieldVideo(HiggsfieldMcp(token_provider=access_token), split_at=10, chain=True, poll_wait=720,
                           measure_credits=True)


class TeamFWorkflow(Workflow):
    """Expose the model before HITL 2 hashing. The reviewer submits the visible selection."""
    def __init__(self, db_path, checkpoint_path, *, collection, creative=None, video=None, **options):
        """options는 C의 Workflow 인자(publication, mode, usage_basis, poll_interval, poll_deadline 등)를 그대로 넘긴다.
        실제 연동은 scripts/run_live.py처럼 mode="integration"과 외부 publication을 명시해야 한다."""
        # 그래프 제한 시간은 HITL 3 승인부터 잰다. 10초+10초는 제출 안에서 앞부분(5~6분)을 기다리므로 30분.
        options.setdefault("poll_deadline", 1800)
        super().__init__(db_path, checkpoint_path, collection=WithModel(collection),
            creative=creative or BeautyCreative(),
            video=video or team_video(), **options)

    def snapshot(self, job_id, *, ignore_pending=False):
        state = super().snapshot(job_id, ignore_pending=ignore_pending)
        review = state.get("review")
        if review and review["stage"] == "analysis":
            review["default_image_ids"] = [MODEL]
        return state

    def review(self, job_id, request, actor_id):
        if request.stage == "analysis" and request.action == "approve" and MODEL not in request.image_ids:
            raise ValueError("승인할 이미지 목록에 고정 모델 사진을 포함하세요.")
        return super().review(job_id, request, actor_id)
