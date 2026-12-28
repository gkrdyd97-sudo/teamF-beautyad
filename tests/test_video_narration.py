"""자막 대신 내레이션: 문장 나누기, 배치, 음성 먼저 제출, 음성 대기, 실제 합성(도구 있을 때)."""
import json
import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import httpx

from app.video import narration
from app.video.service import HiggsfieldMcp, HiggsfieldVideo
from tests.test_video_service import FakeServer, make_request, tool_reply


class NarrationUnitTest(unittest.TestCase):
    def test_acronym_read_letter_by_letter(self):
        self.assertEqual(narration.spoken("쥬베시스 PDLLA 크림"), "쥬베시스 피디엘엘에이 크림")

    def test_lines_follow_scene_starts(self):
        script = make_request().approved_script.script
        script.script = " / ".join(f"줄{i}" for i in range(len(script.scenes)))
        lines = narration.narration_lines(script)
        starts, at = [], 0
        for s in script.scenes:
            starts.append(at); at += s.seconds
        self.assertEqual([s for s, _ in lines], starts)
        script.script = "한 줄뿐"
        if len(script.scenes) > 1:
            with self.assertRaisesRegex(ValueError, "컷 수"):
                narration.narration_lines(script)

    def test_engines_build_requests(self):
        for engine in narration.ENGINES:
            p = narration.tts_params("문장", "v", engine)
            self.assertEqual((p["prompt"], p["voice_id"], p["use_unlim"]), ("문장", "v", False))
        with self.assertRaisesRegex(ValueError, "음성 엔진"):
            narration.tts_params("문장", "v", "nope")

    def test_schedule_pushes_overlap_and_rejects_overflow(self):
        self.assertEqual(narration.schedule([0, 3, 6], [3.0, 4.2, 1.0], 20), [0.2, 3.4, 7.8])
        # 조금 넘치면 간격을 줄여 맞춘다
        self.assertEqual(narration.schedule([0, 3], [3.0, 16.9], 20), [0.0, 3.1])
        with self.assertRaisesRegex(ValueError, "영상보다 김"):
            narration.schedule([0, 3], [3.0, 18.0], 20)


class NarrationServiceTest(unittest.TestCase):
    music = False

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def svc(self, *replies):
        server = FakeServer(*replies)
        client = httpx.Client(transport=httpx.MockTransport(server))
        mcp = HiggsfieldMcp(client, token="test")
        return HiggsfieldVideo(mcp, download_dir=self.tmp.name, voice="voice-1", music=self.music, split_at=None, check_start_image=False), server

    def request(self):
        request = make_request()
        script = request.approved_script.script
        script.script = " / ".join("문장" for _ in script.scenes)
        return request

    def test_voice_submitted_before_video_and_failure_stops_video(self):
        request = self.request()
        n = len(request.approved_script.script.scenes)
        svc, server = self.svc(*[tool_reply({"results": [{"id": f"a{i}"}]}) for i in range(n)],
                               tool_reply({"results": [{"id": "job-hf-1"}]}))
        with patch("app.video.service.tools", return_value=("ffmpeg", "font")):
            self.assertEqual(svc.submit_video(request).status, "PROCESSING")
        names = [json.loads(c.content)["params"]["name"] for c in server.calls]
        self.assertEqual(names, ["generate_audio"] * n + ["generate_video"])
        self.assertEqual(json.loads(server.calls[0].content)["params"]["arguments"]["params"]["voice_id"], "voice-1")

        svc2, server2 = self.svc(httpx.Response(500))
        with patch("app.video.service.tools", return_value=("ffmpeg", "font")):
            result = svc2.submit_video(self.request())
        self.assertEqual((result.status, result.error_code), ("FAILED", "VOICE_SUBMIT_FAILED"))
        self.assertNotIn("generate_video", [json.loads(c.content)["params"]["name"] for c in server2.calls])

    def test_music_submitted_with_voice_from_start(self):
        self.music = True
        request = self.request()
        n = len(request.approved_script.script.scenes)
        svc, server = self.svc(*[tool_reply({"results": [{"id": f"a{i}"}]}) for i in range(n + 1)],
                               tool_reply({"results": [{"id": "job-hf-1"}]}))
        with patch("app.video.service.tools", return_value=("ffmpeg", "font")):
            svc.submit_video(request)
        music = json.loads(server.calls[n].content)["params"]["arguments"]["params"]
        video = json.loads(server.calls[n + 1].content)["params"]["arguments"]["params"]
        self.assertEqual(video["model"], "kling4_0")  # 예전 버그: 음악 요청이 영상 요청을 덮어썼다
        self.assertEqual((music["model"], music["force_instrumental"]), ("elevenlabs_music_v2_5", True))
        self.assertEqual(svc._voices[request.operation_id][-1][0], None)

    def test_video_waits_for_voice(self):
        svc, _ = self.svc(tool_reply({"generation": {"id": "job-hf-1", "status": "completed",
                                                     "results": {"rawUrl": "https://cdn.example.com/v.mp4"}}}),
                          tool_reply({"generation": {"id": "a0", "status": "in_progress"}}))
        svc._voices["op"] = [(0, "a0")]
        self.assertEqual(svc.get_video_status("op", "job-hf-1", 1).status, "PROCESSING")


class NarrationMixTest(unittest.TestCase):
    def test_audio_replaced_with_narration(self):
        try:
            from app.video.overlay import tools
            ffmpeg, _ = tools()
        except ValueError:
            self.skipTest("합성 도구 없음")
        import subprocess
        tmp = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, tmp)
        video = tmp / "v.mp4"
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=blue:s=72x128:d=3",
                        "-f", "lavfi", "-i", "sine=f=200:d=3", "-shortest", "-c:v", "libx264", "-c:a", "aac",
                        str(video)], check=True)
        src = tmp / "s.wav"
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                        "aevalsrc=if(gt(t\\,0.3)\\,0.5*sin(2*PI*880*t)\\,0):s=44100:d=1.3", str(src)], check=True)
        clip = tmp / "c.wav"
        length = narration.prepare_clip(ffmpeg, src, clip)
        self.assertAlmostEqual(length, 1.0, delta=0.1)  # 앞 무음 제거
        sha = narration.mix(video, ffmpeg, [(clip, 1.0)])
        self.assertEqual(len(sha), 64)
        out = tmp / "o.wav"
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", str(video), "-ac", "1", str(out)], check=True)
        with wave.open(str(out)) as w:
            rate = w.getframerate(); frames = w.readframes(w.getnframes())
        import array
        pcm = array.array("h", frames)
        quiet = max(abs(x) for x in pcm[: int(rate * 0.8)])
        loud = max(abs(x) for x in pcm[int(rate * 1.2): int(rate * 1.8)])
        self.assertLess(quiet, 300)     # 원래 200Hz 소리는 사라짐
        self.assertGreater(loud, 3000)  # 1초 지점부터 내레이션

        # 배경음악은 0초부터 깔린다
        bed = tmp / "bed.wav"
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=f=300:d=4", str(bed)], check=True)
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=blue:s=72x128:d=3",
                        "-c:v", "libx264", str(video)], check=True)
        narration.mix(video, ffmpeg, [(clip, 1.0)], music=bed, duration=3.0)
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", str(video), "-ac", "1", str(out)], check=True)
        with wave.open(str(out)) as w:
            pcm = array.array("h", w.readframes(w.getnframes()))
        self.assertGreater(max(abs(x) for x in pcm[int(rate * 0.4): int(rate * 0.8)]), 300)  # 말하기 전에도 음악
