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


class ChainGraphTest(unittest.TestCase):
    """10초+10초 이어 받기가 C 그래프(작업 ID 대조·조회 전용)를 통과해 HITL 4까지 가는지."""
    def test_chain_reaches_video_review_with_stable_task_id(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        done = lambda i: tool_reply({"job": {"id": i, "status": "completed",
                                             "results": {"rawUrl": f"https://example.com/{i}.mp4"}}})
        server = FakeServer(
            tool_reply({"results": [{"id": "a"}]}), done("a"), httpx.Response(200, content=b"A"),
            tool_reply({"media_id": "m-1", "upload_url": "https://up.example.com/put"}), httpx.Response(200),
            tool_reply({}), tool_reply({"results": [{"id": "b"}]}),
            done("a"), done("b"), httpx.Response(200, content=b"A"), httpx.Response(200, content=b"B"))
        client = httpx.Client(transport=httpx.MockTransport(server))
        self.addCleanup(client.close)
        service = HiggsfieldVideo(HiggsfieldMcp(client, token="test"), download_dir=tmp.name, captions=False,
                                  voice=None, split_at=10, chain=True, check_start_image=False, sleep=lambda s: None)
        plan = dict(PLAN, hero_feature_id="F001", used_feature_ids=["F001"],
                    scenes=[dict(s, seconds=n) for s, n in zip(PLAN["scenes"], (3, 3, 4, 7, 3))])
        workflow = Workflow(creative=BeautyCreative(llm=lambda *_: plan), video=service)
        self.addCleanup(workflow.close)

        def joined(ffmpeg, pieces, out):
            Path(out).write_bytes(b"".join(Path(p).read_bytes() for p in pieces))
            return "0" * 64
        patches = [patch("app.video.service.media_id", side_effect=str),
                   patch("app.video.service.tools", return_value=("ffmpeg", "font")),
                   patch("app.video.service.last_frame", return_value=b"png"),
                   patch("app.video.service.concat", side_effect=joined)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        state = workflow.start("chain", "oliveyoung", "https://example.com/rank")
        pid = state["payload"]["products"][0]["product_id"]
        for extra in ({"product_id": pid}, {"product_id": pid, "feature_ids": ["F001"], "image_ids": ["IMG001"]}, {}):
            r = state["review"]
            state = workflow.review(state["job_id"], ReviewRequest(
                request_id="c-" + r["review_id"], review_id=r["review_id"], stage=r["stage"],
                target_hash=r["target_hash"], action="approve", **extra), "test-reviewer")
        self.assertEqual(state["status"], "WAITING_VIDEO_APPROVAL", state["payload"].get("error"))
        video = state["review"]["target"]["video"]
        self.assertEqual(video["provider_task_id"], "a+b")
        self.assertEqual(Path(video["artifact_ref"]).read_bytes(), b"AB")
        names = [json.loads(r.content)["params"]["name"] for r in server.calls]
        self.assertEqual(names.count("generate_video"), 2)
