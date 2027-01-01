"""자막·AI 표시 합성 계획 검사. 이미지 도구 없이 도는 부분만 기본 실행한다."""
import importlib.util
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from app.video import overlay
from app.video.overlay import subtitles
from tests.test_video_service import FakeServer, HiggsfieldMcp, HiggsfieldVideo, httpx, make_request

HAS_TOOLS = (importlib.util.find_spec("imageio_ffmpeg") and importlib.util.find_spec("PIL")
             and Path(os.getenv("TEAMF_KOREAN_FONT", "C:/Windows/Fonts/malgunbd.ttf")).exists())


def captioned_request():
    request = make_request()
    script = request.approved_script.script
    base = script.scenes[0]
    script.scenes = [base.model_copy(update={"seconds": s, "description": f"컷{i} | 자막: 자막{i}"})
                     for i, s in enumerate((3, 3, 4, 6, 4))]
    return request


class OverlayTest(unittest.TestCase):
    def test_subtitles_follow_scene_times(self):
        script = captioned_request().approved_script.script
        self.assertEqual(subtitles(script), [(0, 3, "자막0"), (3, 6, "자막1"), (6, 10, "자막2"),
                                             (10, 16, "자막3"), (16, 20, "자막4")])

    def test_missing_tools_stop_before_generation(self):
        server = FakeServer()
        client = httpx.Client(transport=httpx.MockTransport(server))
        svc = HiggsfieldVideo(HiggsfieldMcp(client, token="t"), download_dir=".")
        with patch.object(overlay, "tools", side_effect=ValueError("자막 합성 도구 필요")), \
                patch("app.video.service.tools", side_effect=ValueError("자막 합성 도구 필요")):
            with self.assertRaisesRegex(ValueError, "자막 합성 도구"):
                svc.submit_video(captioned_request())
        self.assertEqual(server.calls, [])

    @unittest.skipUnless(HAS_TOOLS, "optional video editing dependencies")
    def test_caption_layers_skip_comparison_window_and_keep_ai_label(self):
        script = captioned_request().approved_script.script
        layers = overlay.caption_layers(script, overlay.tools()[1], busy=(10, 14))
        times = [(y, a, b) for _, y, a, b in layers]
        self.assertFalse(any(y < overlay.CAPTION_Y for y, _, _ in times))  # 위쪽 표시 없음
        self.assertIn((overlay.CAPTION_Y, 16, 21), times)
        self.assertIn((overlay.CAPTION_Y, 14, 16), times)
        self.assertNotIn((overlay.CAPTION_Y, 10, 16), times)
        self.assertTrue(all(y + 120 <= 1024 for _, y, _, _ in layers))


class EndCardTest(unittest.TestCase):
    def setUp(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow 없음")

    def card(self, size, product_box):
        from io import BytesIO
        from PIL import Image, ImageDraw
        img = Image.new("RGB", size, (180, 210, 235))
        ImageDraw.Draw(img).rectangle(product_box, fill=(20, 30, 90))
        buf = BytesIO(); img.save(buf, "PNG")
        png, y, a, b = overlay.end_card_layer(buf.getvalue(), 18, 21)
        return Image.open(BytesIO(png)).convert("RGB"), (y, a, b)

    def test_fills_frame_and_keeps_product(self):
        # 가로로 긴 제품 사진: 위아래 띠 없이 꽉 채우고, 오른쪽에 치우친 제품도 화면 안에 들어온다.
        out, timing = self.card((1000, 700), (650, 250, 760, 600))
        self.assertEqual((out.size, timing), ((720, 1280), (0, 18, 21)))
        dark = [x for x in range(0, 720, 4) if out.getpixel((x, 640))[2] < 120]
        self.assertTrue(dark and 0 < dark[0] and dark[-1] < 716)           # 제품 전체가 보임
        self.assertEqual(out.getpixel((360, 2)), out.getpixel((360, 1277)))  # 위아래 같은 배경(띠 없음)
