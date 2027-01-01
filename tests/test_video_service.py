"""B: HiggsfieldVideo(MCP) 단위 테스트. httpx.MockTransport로 외부 호출·과금 없이 검증한다."""
import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import httpx
from unittest.mock import patch

from app.shared.contracts import content_hash
from app.shared.schemas import (AdScript, ApprovalRecord, ApprovedScript, Scene, VerifiedFeature,
                                VerifiedImage, VideoRequest)
from app.video.service import HiggsfieldMcp, HiggsfieldVideo

NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)
MEDIA = "c36a6da4-9625-457b-baee-1d92cc51ddaf"
PACK = "5c3d0b7a-bd77-4834-955b-b0b80844f3af"
IMG = f"https://d2ol7oe51mr4n9.cloudfront.net/user/{MEDIA}.png"
APPROVED = dict(approval_id="ap-1", approved_by="reviewer", approved_at=NOW)


def make_request(model="kling4_0", duration=20):
    scenes = [Scene(seconds=duration, description="컷", video_prompt="Close-up of glossy lips")]
    script = AdScript(product_id="TINT-1", version=1, target="20대", hook="훅", script="대본",
                      used_feature_ids=["F1"], scenes=scenes, video_prompt="[0-20s] Close-up of glossy lips",
                      duration_seconds=duration, aspect_ratio="9:16", reference_image_url=IMG,
                      provider_model=model, estimated_credits=60, credit_limit=60)
    approval = ApprovalRecord(approval_id="ap-3", job_id="job-1", review_id="rv-3", request_id="rq-3",
                              stage="script", action="approve", target_hash=content_hash(script),
                              actor_id="reviewer", created_at=NOW)
    return VideoRequest(job_id="job-1", operation_id="job-1:video:1", video_version=1,
                        approved_script=ApprovedScript(script=script, approval=approval),
                        verified_features=[VerifiedFeature(feature_id="F1", product_id="TINT-1", claim="발색",
                                                           evidence_ids=["E1"], **APPROVED)],
                        verified_images=[VerifiedImage(image_id="IMG1", product_id="TINT-1", image_url=IMG,
                                                       **APPROVED)],
                        reference_image_url=IMG)


def tool_reply(data, sse=False, error=False):
    def build(req):
        body = {"jsonrpc": "2.0", "id": json.loads(req.content)["id"],
                "result": {"isError": error, "content": [{"type": "text", "text": json.dumps(data)}]}}
        if sse:
            return httpx.Response(200, text=f"event: message\ndata: {json.dumps(body)}\n\n",
                                  headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=body)
    return build


class FakeServer:
    """initialize/initialized에는 자동 응답하고, tools/call과 GET에는 준비한 응답을 순서대로 준다."""

    def __init__(self, *replies):
        self.replies, self.calls, self.downloads = list(replies), [], []

    def __call__(self, req):
        if req.method in ("GET", "PUT"):
            self.downloads.append(req)
            return self.replies.pop(0)
        msg = json.loads(req.content)
        if msg["method"] == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": msg["id"], "result": {}},
                                  headers={"mcp-session-id": "sess-1"})
        if msg["method"] == "notifications/initialized":
            return httpx.Response(202)
        self.calls.append(req)
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item(req) if callable(item) else item


class VideoServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def svc(self, *replies):
        server = FakeServer(*replies)
        client = httpx.Client(transport=httpx.MockTransport(server))
        mcp = HiggsfieldMcp(client, token="test-token")
        return HiggsfieldVideo(mcp, download_dir=self.tmp.name, captions=False, voice=None, split_at=None, check_start_image=False), server

    def test_unapproved_production_stops_before_any_spend(self):
        from app.video.production import Production
        server = FakeServer(tool_reply({"results": [{"id": "job-hf-1"}]}))
        mcp = HiggsfieldMcp(httpx.Client(transport=httpx.MockTransport(server)), token="test-token")
        svc = HiggsfieldVideo(mcp, download_dir=self.tmp.name, captions=False, voice="voice-1", music=False,
                              split_at=None, check_start_image=False, approved_production=True)
        result = svc.submit_video(make_request())   # 대본에 제작 조건 태그 없음
        self.assertEqual((result.status, result.error_code), ("FAILED", "PRODUCTION_NOT_APPROVED"))
        self.assertEqual(server.calls, [])
        approved = make_request()
        script = approved.approved_script.script
        other = Production("voice-2", svc.voice_engine, False, False).tag()   # 승인한 음성과 다름
        script.scenes[-1].description += f" {other}"
        svc2 = HiggsfieldVideo(mcp, download_dir=self.tmp.name, captions=False, voice="voice-1", music=False,
                               split_at=None, check_start_image=False, approved_production=True)
        self.assertEqual(svc2.submit_video(approved).error_code, "PRODUCTION_NOT_APPROVED")
        self.assertEqual(server.calls, [])

    def test_submit_calls_generate_video_with_approved_prompt(self):
        svc, server = self.svc(tool_reply({"results": [{"id": "job-hf-1"}]}))
        result = svc.submit_video(make_request())
        self.assertEqual((result.status, result.provider_task_id), ("PROCESSING", "job-hf-1"))
        req = server.calls[0]
        self.assertEqual(req.headers["Authorization"], "Bearer test-token")
        self.assertEqual(req.headers["Mcp-Session-Id"], "sess-1")
        params = json.loads(req.content)["params"]
        self.assertEqual(params["name"], "generate_video")
        self.assertEqual(params["arguments"]["params"], {
            "model": "kling4_0", "prompt": "[0-20s] Close-up of glossy lips", "duration": 20,
            "aspect_ratio": "9:16", "mode": "image-to-video", "resolution": "720p",
            "medias": [{"role": "start_image", "value": MEDIA}]})

    def test_product_element_sent_to_kling(self):
        request = make_request()
        el = "f37c5c8f-11d4-4f1b-9fed-8ffe10a93602"
        request.verified_images.append(request.verified_images[0].model_copy(update={"image_id": f"element:{el}"}))
        svc, _ = self.svc()
        self.assertEqual(svc.build_params(request)["kling_element_ids"], [el])
        request.verified_images[-1] = request.verified_images[0].model_copy(update={"image_id": "element:bad"})
        with self.assertRaisesRegex(ValueError, "요소 ID"):
            svc.build_params(request)
        self.assertNotIn("kling_element_ids", svc.build_params(make_request()))

    def test_status_waits_between_checks_without_resubmitting(self):
        server = FakeServer(*[tool_reply({"generation": {"id": "job-hf-1", "status": "in_progress"}})] * 3,
                            tool_reply({"generation": {"id": "job-hf-1", "status": "failed"}}))
        slept = []
        svc = HiggsfieldVideo(HiggsfieldMcp(httpx.Client(transport=httpx.MockTransport(server)), token="t"),
                              download_dir=self.tmp.name, voice=None, split_at=None, check_start_image=False, poll_wait=60, poll_interval=20, sleep=slept.append)
        self.assertEqual(svc.get_video_status("job-1:video:1", "job-hf-1", 1).status, "FAILED")
        self.assertEqual(slept, [20, 20, 20])
        self.assertEqual({json.loads(c.content)["params"]["name"] for c in server.calls}, {"job_status"})

    def png(self, size, color=(200, 180, 230)):
        from io import BytesIO
        from PIL import Image
        buf = BytesIO()
        Image.new("RGB", size, color).save(buf, "PNG")
        return buf.getvalue()

    def test_split_into_two_ten_second_parts(self):
        request = make_request()
        script = request.approved_script.script
        svc, _ = self.svc()
        svc.split_at, svc.resolution = 10, "1080p"
        bounds = [sum(s.seconds for s in script.scenes[:i + 1]) for i in range(len(script.scenes))]
        parts = svc.build_parts(request)
        if 10 not in bounds[:-1]:
            self.assertEqual(len(parts), 1)  # 컷 경계가 아니면 나누지 않는다
            return
        self.assertEqual([p["duration"] for p in parts], [10, script.duration_seconds - 10])
        self.assertTrue(all(p["medias"] == parts[0]["medias"] and p["resolution"] == "1080p" for p in parts))
        self.assertTrue(parts[1]["prompt"].count("[0-") == 1 and "Keep the same woman" in parts[1]["prompt"])

    def chain_request(self):
        request = make_request()
        script = request.approved_script.script
        script.scenes = [Scene(seconds=10, description="앞", video_prompt="Applies cream"),
                         Scene(seconds=10, description="뒤", video_prompt="Close-up smile")]
        script.video_prompt = ("LOOK. Keep the same woman. [0-10s] Applies cream [10-20s] Close-up smile "
                               "Natural blinking and breathing, visible baby hairs, no heavy retouching; "
                               "slow movements with gentle ease-in and ease-out; relaxed natural smile; "
                               "no sudden zoom, whip pan or camera spin. Avoid: flicker.")
        return request

    def chain_svc(self, *replies, **kw):
        server = FakeServer(*replies)
        svc = HiggsfieldVideo(HiggsfieldMcp(httpx.Client(transport=httpx.MockTransport(server)), token="t"),
                              download_dir=self.tmp.name, voice=None, check_start_image=False, split_at=10, **kw)
        return svc, server

    def generated(self, server):
        return [json.loads(c.content)["params"]["arguments"] for c in server.calls
                if json.loads(c.content)["params"]["name"] == "generate_video"]

    DONE_A = {"generation": {"id": "a", "status": "completed", "results": {"rawUrl": "https://cdn.example.com/a.mp4"}}}

    def upload_ok(self):
        return [tool_reply({"uploads": [{"media_id": "m-1", "upload_url": "https://up.example.com/put"}]}),
                httpx.Response(200), tool_reply({})]

    def test_chain_finishes_inside_submit_from_first_half_last_frame(self):
        # 제출 단계에서 앞부분을 보내고, 끝나길 기다려 그 마지막 프레임으로 뒷부분을 보낸다(연결 지점 자세 튐 방지).
        slept = []
        svc, server = self.chain_svc(
            tool_reply({"results": [{"id": "a"}]}),
            tool_reply({"generation": {"id": "a", "status": "processing"}}),
            tool_reply(self.DONE_A), httpx.Response(200, content=b"A"), *self.upload_ok(),
            tool_reply({"results": [{"id": "b"}]}),
            tool_reply({"generation": {"id": "a", "status": "processing"}}),
            sleep=slept.append)
        request = self.chain_request()
        with patch("app.video.service.tools", return_value=("ffmpeg", "font")), \
                patch("app.video.service.last_frame", return_value=b"png-bytes"):
            result = svc.submit_video(request)
            self.assertEqual((result.status, result.provider_task_id), ("PROCESSING", "a+b"))
            self.assertEqual(slept, [20])
            gens = self.generated(server)
            self.assertEqual(len(gens), 2)
            self.assertEqual(gens[0]["params"]["medias"][0], {"role": "start_image", "value": MEDIA})
            part2 = gens[1]["params"]
            self.assertEqual(part2["medias"][0], {"role": "start_image", "value": "m-1"})
            self.assertEqual(part2["duration"], 10)
            self.assertIn("[0-10s] Close-up smile", part2["prompt"])
            self.assertIn("Keep the same woman", part2["prompt"])
            put = [d for d in server.downloads if d.method == "PUT"][0]
            self.assertEqual((put.content, put.headers.get("authorization")), (b"png-bytes", None))
            # 상태 조회는 조회만: 작업 ID가 그대로이고 새 생성 요청이 없다. 같은 제출을 다시 불러도 재전송하지 않는다.
            status = svc.get_video_status(request.operation_id, "a+b", 1)
            self.assertEqual((status.status, status.provider_task_id), ("PROCESSING", "a+b"))
            self.assertIs(svc.submit_video(request), result)
        self.assertEqual(len(self.generated(server)), 2)

    def test_chain_never_resends_uncertain_second_half(self):
        svc, server = self.chain_svc(
            tool_reply({"results": [{"id": "a"}]}),
            tool_reply(self.DONE_A), httpx.Response(200, content=b"A"), *self.upload_ok(),
            httpx.ReadTimeout("lost"))
        request = self.chain_request()
        with patch("app.video.service.tools", return_value=("ffmpeg", "font")), \
                patch("app.video.service.last_frame", return_value=b"png"):
            result = svc.submit_video(request)
            self.assertEqual((result.status, result.error_code, result.provider_task_id),
                             ("UNKNOWN", "SPLIT_SUBMIT_PARTIAL", "a"))
            self.assertIs(svc.submit_video(request), result)
        self.assertEqual(len(self.generated(server)), 2)

    def test_chain_upload_failure_spends_nothing_on_second_half(self):
        bad = [httpx.Response(200, content=b"A"),
               tool_reply({"media_id": "m-1", "upload_url": "https://up.example.com/put"}), httpx.Response(403)]
        svc, server = self.chain_svc(tool_reply({"results": [{"id": "a"}]}), tool_reply(self.DONE_A), *bad, *bad)
        request = self.chain_request()
        with patch("app.video.service.tools", return_value=("ffmpeg", "font")), \
                patch("app.video.service.last_frame", return_value=b"png"):
            result = svc.submit_video(request)
        self.assertEqual((result.status, result.error_code, result.provider_task_id),
                         ("UNKNOWN", "CHAIN_FRAME_FAILED", "a"))
        self.assertEqual(len(self.generated(server)), 1)

    def test_chain_first_half_failure_or_timeout_sends_no_second_half(self):
        svc, server = self.chain_svc(tool_reply({"results": [{"id": "a"}]}),
                                     tool_reply({"generation": {"id": "a", "status": "failed"}}))
        result = svc.submit_video(self.chain_request())
        self.assertEqual((result.status, result.error_code), ("FAILED", "PROVIDER_FAILED"))
        self.assertEqual(len(self.generated(server)), 1)
        running = tool_reply({"generation": {"id": "a", "status": "processing"}})
        svc, server = self.chain_svc(tool_reply({"results": [{"id": "a"}]}), running, running, running,
                                     chain_wait=40, sleep=lambda s: None)
        result = svc.submit_video(self.chain_request())
        self.assertEqual((result.status, result.error_code, result.provider_task_id),
                         ("UNKNOWN", "CHAIN_FIRST_TIMEOUT", "a"))
        self.assertEqual(len(self.generated(server)), 1)

    def measured_svc(self, *replies):
        server = FakeServer(*replies)
        client = httpx.Client(transport=httpx.MockTransport(server))
        return HiggsfieldVideo(HiggsfieldMcp(client, token="t"), download_dir=self.tmp.name, voice=None,
                               split_at=None, check_start_image=False, measure_credits=True), server

    def test_measured_credits_sum_video_spend_after_submit(self):
        old = {"display_name": "Kling 4.0", "credits": -25, "action": "spend", "created_at": "2026-12-29T01:00:00Z"}
        svc, server = self.measured_svc(
            tool_reply({"items": [old], "next_cursor": 1}),                     # 제출 전 기준점
            tool_reply({"results": [{"id": "job-hf-1"}]}),
            tool_reply({"generation": {"id": "job-hf-1", "status": "completed",
                                       "results": {"rawUrl": "https://cdn.example.com/v.mp4"}}}),
            httpx.Response(200, content=b"video"),
            tool_reply({"items": [
                {"display_name": "Seed Audio 1.5", "credits": -0.32, "action": "spend", "created_at": "2026-12-29T02:00:03Z"},
                {"display_name": "Kling 4.0", "credits": -50, "action": "spend", "created_at": "2026-12-29T02:00:02Z"},
                {"display_name": "ElevenLabs Music v2.5", "credits": -3.06, "action": "spend", "created_at": "2026-12-29T02:00:01Z"},
                old], "next_cursor": 4}))
        request = make_request()
        svc.submit_video(request)
        result = svc.get_video_status(request.operation_id, "job-hf-1", 1)
        self.assertEqual((result.status, result.used_credits), ("COMPLETED", 54))   # 영상 50 + 음성·음악 3.38, 올림
        report = json.loads(Path(result.artifact_ref).with_suffix(".qa.json").read_text(encoding="utf-8"))
        self.assertEqual(report["credits"]["other"], 3.38)
        self.assertEqual(len(report["credits"]["items"]), 3)

    def test_unmeasurable_credits_are_none_not_estimate(self):
        svc, _ = self.measured_svc(
            httpx.ReadTimeout("lost"), tool_reply({"results": [{"id": "job-hf-1"}]}),
            tool_reply({"generation": {"id": "job-hf-1", "status": "completed",
                                       "results": {"rawUrl": "https://cdn.example.com/v.mp4"}}}),
            httpx.Response(200, content=b"video"))
        request = make_request()
        svc.submit_video(request)
        result = svc.get_video_status(request.operation_id, "job-hf-1", 1)
        self.assertEqual((result.status, result.used_credits), ("COMPLETED", None))

    def test_resolution_must_be_known(self):
        with self.assertRaisesRegex(ValueError, "해상도"):
            HiggsfieldVideo(HiggsfieldMcp(token="t"), resolution="4k")

    def test_start_image_must_be_9_16_before_any_cost(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow 없음")
        svc, server = self.svc()
        svc.check_start_image = True
        request = make_request()
        with patch.object(svc, "_fetch_image", return_value=self.png((684, 1372))):
            with self.assertRaisesRegex(ValueError, "9:16"):
                svc.submit_video(request)
        self.assertFalse(server.calls)
        with patch.object(svc, "_fetch_image", return_value=self.png((1080, 1920))):
            with self.assertRaisesRegex(ValueError, "고정 모델"):
                svc.submit_video(request)
        self.assertFalse(server.calls)
        from app.video.model_reference import start_frame
        from io import BytesIO
        buf = BytesIO()
        start_frame().save(buf, "PNG")
        with patch.object(svc, "_fetch_image", return_value=buf.getvalue()):
            self.assertEqual(svc._start_image_warnings(request, self.png((60, 60), (205, 185, 232))), [])
            self.assertIn("배경색", svc._start_image_warnings(request, self.png((60, 60), (110, 170, 225)))[0])

    def test_split_status_joins_parts_and_writes_quality_report(self):
        server = FakeServer(
            tool_reply({"generation": {"id": "a", "status": "completed", "results": {"rawUrl": "https://cdn.example.com/a.mp4"}}}),
            tool_reply({"generation": {"id": "b", "status": "completed", "results": {"rawUrl": "https://cdn.example.com/b.mp4"}}}),
            httpx.Response(200, content=b"A"), httpx.Response(200, content=b"B"))
        svc = HiggsfieldVideo(HiggsfieldMcp(httpx.Client(transport=httpx.MockTransport(server)), token="t"),
                              download_dir=self.tmp.name, voice=None, check_start_image=False)
        joined = []
        def fake_concat(ffmpeg, pieces, out):
            joined.append([p.read_bytes() for p in pieces]); out.write_bytes(b"AB"); return "c" * 64
        with patch("app.video.service.tools", return_value=("ffmpeg", "font")), \
                patch("app.video.service.concat", side_effect=fake_concat), \
                patch("app.video.service.quality_check", return_value={"warnings": ["x"], "recommend_regenerate": True}):
            result = svc.get_video_status("job-1:video:1", "a+b", 1)
        self.assertEqual((result.status, result.video_sha256), ("COMPLETED", "c" * 64))
        self.assertEqual(joined, [[b"A", b"B"]])
        report = json.loads(Path(result.artifact_ref).with_suffix(".qa.json").read_text(encoding="utf-8"))
        self.assertTrue(report["recommend_regenerate"])

    def test_packshot_becomes_edited_end_card_not_generated(self):
        request = make_request()
        pack = request.verified_images[0].model_copy(update={"image_id": "packshot:front",
                                                             "image_url": f"https://d2ol7oe51mr4n9.cloudfront.net/user/{PACK}.jpg"})
        request.verified_images.append(pack)
        request.approved_script.script.scenes[-1].description = "제품컷 [end_card:packshot:front]"
        svc, server = self.svc(httpx.Response(200, content=b"pack-bytes"),
                               tool_reply({"results": [{"id": "job-hf-1"}]}))
        # 영상 모델에는 시작 이미지만 보낸다(제품은 편집에서 실제 사진으로).
        self.assertEqual(svc.build_params(request)["medias"], [{"role": "start_image", "value": MEDIA}])
        with patch("app.video.service.tools", return_value=("ffmpeg", "font")), \
                patch("app.video.service.end_card_layer", side_effect=lambda c, a, b, s=1: (c, 0, a, b)):
            self.assertEqual(svc.submit_video(request).status, "PROCESSING")
        self.assertEqual(svc._overlays["job-1:video:1"][1], [(b"pack-bytes", 0, 18, 21, 0.4)])  # 0.4초 디졸브
        self.assertEqual(server.downloads[0].url.path, f"/user/{PACK}.jpg")
        request.approved_script.script.scenes[-1].description = "제품컷 [end_card:packshot:missing]"
        with self.assertRaisesRegex(ValueError, "승인 이미지에 없음"):
            svc.build_params(request)

    def test_media_must_be_higgsfield_upload_id(self):
        from app.video.service import media_id
        self.assertEqual(media_id(IMG), MEDIA)
        self.assertEqual(media_id(PACK), PACK)
        for bad in ["https://example.com/tint.jpg", f"http://d2ol7oe51mr4n9.cloudfront.net/u/{MEDIA}.png"]:
            with self.assertRaisesRegex(ValueError, "업로드"):
                media_id(bad)

    def test_sse_response_is_parsed(self):
        svc, _ = self.svc(tool_reply({"results": [{"id": "job-hf-2"}]}, sse=True))
        self.assertEqual(svc.submit_video(make_request()).provider_task_id, "job-hf-2")

    def test_same_operation_is_not_sent_twice(self):
        svc, server = self.svc(tool_reply({"results": [{"id": "job-hf-1"}]}))
        svc.submit_video(make_request())
        self.assertEqual(svc.submit_video(make_request()).provider_task_id, "job-hf-1")
        self.assertEqual(len(server.calls), 1)

    def test_timeout_is_unknown_and_never_retried(self):
        svc, server = self.svc(httpx.ReadTimeout("timeout"))
        result = svc.submit_video(make_request())
        self.assertEqual((result.status, result.provider_task_id, result.error_code),
                         ("UNKNOWN", None, "SUBMISSION_UNKNOWN"))
        self.assertEqual(svc.submit_video(make_request()), result)
        self.assertEqual(len(server.calls), 1)

    def test_auth_rejection_is_failed(self):
        svc, _ = self.svc(httpx.Response(401))
        result = svc.submit_video(make_request())
        self.assertEqual((result.status, result.error_code), ("FAILED", "SUBMIT_REJECTED_AUTH_401"))

    def test_tool_error_or_bad_output_is_unknown(self):
        svc, _ = self.svc(tool_reply({"message": "x"}, error=True))
        self.assertEqual(svc.submit_video(make_request()).status, "UNKNOWN")
        svc, _ = self.svc(tool_reply({"results": []}))
        self.assertEqual(svc.submit_video(make_request()).status, "UNKNOWN")

    def test_rejects_unsupported_model_or_duration_before_any_call(self):
        svc, server = self.svc()
        with self.assertRaisesRegex(ValueError, "지원하지 않는"):
            svc.submit_video(make_request(model="seedance_2_0"))
        with self.assertRaisesRegex(ValueError, "길이 범위"):
            svc.submit_video(make_request(duration=31))
        self.assertEqual(server.calls, [])

    def test_status_mapping(self):
        svc, server = self.svc(tool_reply({"job": {"id": "job-hf-1", "status": "in_progress"}}),
                               tool_reply({"job": {"id": "job-hf-1", "status": "nsfw"}}),
                               tool_reply({"job": {"id": "other", "status": "completed"}}))
        self.assertEqual(svc.get_video_status("op", "job-hf-1", 1).status, "PROCESSING")
        failed = svc.get_video_status("op", "job-hf-1", 1)
        self.assertEqual((failed.status, failed.error_code), ("FAILED", "PROVIDER_NSFW"))
        self.assertIsNone(failed.used_credits)  # 환급을 가정하지 않음: 비용은 모름
        mismatch = svc.get_video_status("op", "job-hf-1", 1)
        self.assertEqual((mismatch.status, mismatch.error_code), ("UNKNOWN", "STATUS_ID_MISMATCH"))
        self.assertEqual(json.loads(server.calls[0].content)["params"],
                         {"name": "job_status", "arguments": {"jobId": "job-hf-1"}})

    def test_completed_downloads_and_hashes(self):
        video = b"fake-mp4-bytes"
        svc, server = self.svc(
            tool_reply({"results": [{"id": "job-hf-1"}]}),
            tool_reply({"generation": {"id": "job-hf-1", "status": "completed",
                                       "results": {"rawUrl": "https://cdn.example.com/v.mp4"}}}),
            httpx.Response(200, content=video))
        svc.submit_video(make_request())
        result = svc.get_video_status("job-1:video:1", "job-hf-1", 1)
        self.assertEqual(result.status, "COMPLETED")
        self.assertEqual(result.video_sha256, hashlib.sha256(video).hexdigest())
        self.assertEqual(Path(result.artifact_ref).read_bytes(), video)
        self.assertEqual(result.used_credits, 60)
        self.assertNotIn("Authorization", server.downloads[0].headers)

    def test_discard_artifact_only_inside_download_dir(self):
        svc, _ = self.svc()
        mine = Path(self.tmp.name) / "job-1_video_1.mp4"
        mine.write_bytes(b"x")
        self.assertTrue(svc.discard_artifact(str(mine)))
        self.assertFalse(mine.exists())
        self.assertFalse(svc.discard_artifact(str(mine)))
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as other:
            pass
        self.addCleanup(Path(other.name).unlink, missing_ok=True)
        with self.assertRaisesRegex(ValueError, "임시 영상이 아님"):
            svc.discard_artifact(other.name)
        self.assertTrue(Path(other.name).exists())

    def test_status_errors_become_unknown(self):
        svc, _ = self.svc(httpx.Response(503), httpx.Response(503))
        result = svc.get_video_status("op", "job-hf-1", 1)
        self.assertEqual((result.status, result.error_code), ("UNKNOWN", "STATUS_UNAVAILABLE"))

    def test_missing_token_fails_closed(self):
        mcp = HiggsfieldMcp(httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))), token="")
        with self.assertRaisesRegex(RuntimeError, "HIGGSFIELD_MCP_TOKEN"):
            mcp._headers()


if __name__ == "__main__":
    unittest.main()
