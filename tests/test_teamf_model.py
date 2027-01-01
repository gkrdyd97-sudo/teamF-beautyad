import os
import unittest
from unittest.mock import Mock, patch

from app.collection.mock import MockCollection
from app.creative.service import BeautyCreative, MODEL_LOCK
from app.shared.schemas import ReviewRequest
from app.video.teamf import TeamFWorkflow
from tests.test_creative_service import PLAN
from tests.test_video_service import IMG


class ModelWorkflowTest(unittest.TestCase):
    @patch.dict(os.environ, {"TEAMF_MODEL_URL": IMG})
    def test_preselected_before_approval(self):
        video = Mock()
        creative = BeautyCreative(llm=lambda *_: dict(PLAN, hero_feature_id="F001", used_feature_ids=["F001"]))
        flow = TeamFWorkflow(":memory:", ":memory:", collection=MockCollection(), creative=creative, video=video)
        self.addCleanup(flow.close)
        state = flow.start("test", "oliveyoung", "https://example.com/rank")
        pid = state["payload"]["products"][0]["product_id"]

        def approve(**kwargs):
            r = state["review"]
            req = ReviewRequest(request_id="test-" + r["review_id"], review_id=r["review_id"],
                stage=r["stage"], target_hash=r["target_hash"], action="approve", product_id=pid, **kwargs)
            return flow.review(state["job_id"], req, "tester")

        state = approve()
        defaults = state["review"]["default_image_ids"]
        self.assertEqual(defaults, ["model:teamf"])
        with self.assertRaisesRegex(ValueError, "고정 모델"):
            approve(feature_ids=["F001"], image_ids=["IMG001"])
        state = approve(feature_ids=["F001"], image_ids=["IMG001", *defaults])
        self.assertEqual(state["status"], "WAITING_SCRIPT_APPROVAL")
        self.assertEqual(state["review"]["target"]["reference_image_url"], IMG)
        self.assertIn(MODEL_LOCK, state["review"]["target"]["video_prompt"])
        video.submit_video.assert_not_called()
