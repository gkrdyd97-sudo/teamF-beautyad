"""실제 Workflow와 B 서비스의 연결 검사. 외부 경계만 가짜 응답으로 대체."""
import json
import tempfile
import unittest
from pathlib import Path

import httpx
from unittest.mock import patch

from app.creative.service import BeautyCreative
from app.orchestration.workflow import Workflow
from app.shared.schemas import ReviewRequest
from app.video.service import HiggsfieldMcp, HiggsfieldVideo
from tests.test_creative_service import PLAN
from tests.test_video_service import FakeServer, tool_reply


class VideoGraphTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Mock 수집 데이터의 이미지는 example.com 주소다. 연결 검사이므로 미디어 ID 변환만 대체한다.
        media = patch("app.video.service.media_id", side_effect=str)
        media.start()
        self.addCleanup(media.stop)
        self.server = FakeServer(
            tool_reply({"results": [{"id": "test-task"}]}),
            tool_reply({"job": {"id": "test-task", "status": "processing"}}),
            tool_reply({"job": {"id": "test-task", "status": "completed",
                                "results": {"rawUrl": "https://example.com/test.mp4"}}}),
            httpx.Response(200, content=b"test-video"))
        client = httpx.Client(transport=httpx.MockTransport(self.server))
        self.addCleanup(client.close)
        service = HiggsfieldVideo(HiggsfieldMcp(client, token="test"), download_dir=tmp.name, captions=False, voice=None, split_at=None, check_start_image=False)
        creative = BeautyCreative(llm=lambda *_: dict(PLAN, hero_feature_id="F001", used_feature_ids=["F001"]))
        self.workflow = Workflow(creative=creative, video=service)
        self.addCleanup(self.workflow.close)
        self.state = self.workflow.start("test", "oliveyoung", "https://example.com/rank")
        pid = self.state["payload"]["products"][0]["product_id"]
        self.review(product_id=pid)
        self.review(product_id=pid, feature_ids=["F001"], image_ids=["IMG001"])
        self.assertEqual(self.state["status"], "WAITING_SCRIPT_APPROVAL")
        self.assertFalse(self.server.calls)

    def review(self, action="approve", **kwargs):
        r = self.state["review"]
        req = ReviewRequest(request_id="test-" + r["review_id"], review_id=r["review_id"],
                            stage=r["stage"], target_hash=r["target_hash"], action=action, **kwargs)
        self.state = self.workflow.review(self.state["job_id"], req, "test-reviewer")

    def test_approval_returns_video_for_review(self):
        self.review()
        self.assertEqual(self.state["status"], "WAITING_VIDEO_APPROVAL")
        self.assertEqual([json.loads(r.content)["params"]["name"] for r in self.server.calls],
                         ["generate_video", "job_status", "job_status"])
        video = self.state["review"]["target"]["video"]
        self.assertEqual(video["provider_task_id"], "test-task")
        self.assertEqual(Path(video["artifact_ref"]).read_bytes(), b"test-video")

    def test_cancel_does_not_generate(self):
        self.review("cancel")
        self.assertEqual(self.state["status"], "REJECTED")
        self.assertFalse(self.server.calls)

    def test_timeout_never_resubmits(self):
        self.server.replies = [httpx.ReadTimeout("test")]
        self.review()
        self.assertEqual(self.state["status"], "MANUAL_REQUIRED")
        self.assertEqual(len(self.server.calls), 1)
