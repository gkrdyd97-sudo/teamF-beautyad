"""생성 원본 자동 품질 검사: 실제 ffmpeg로 만든 짧은 영상에서 끊김·배경 변화·비율을 잡는다."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from app.video import quality


class QualityTest(unittest.TestCase):
    def setUp(self):
        try:
            from app.video.overlay import tools
            self.ffmpeg = tools()[0]
        except ValueError:
            self.skipTest("합성 도구 없음")
        self.tmp = Path(tempfile.mkdtemp())

    def clip(self, name, color, size="72x128", d=2):
        out = self.tmp / name
        subprocess.run([self.ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c={color}:s={size}:d={d}",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out)], check=True)
        return out

    def test_unplanned_cut_and_background_change_flagged(self):
        joined = self.tmp / "j.mp4"
        quality.concat(self.ffmpeg, [self.clip("a.mp4", "0x9080c0"), self.clip("b.mp4", "white")], joined)
        report = quality.check(self.ffmpeg, joined)
        self.assertTrue(report["recommend_regenerate"])
        self.assertTrue(any("장면 끊김" in w for w in report["warnings"]))
        self.assertTrue(any("배경" in w for w in report["warnings"]))
        planned = quality.check(self.ffmpeg, joined, planned_cuts=[2.0])
        self.assertFalse(planned["unplanned_cuts"])

    def test_seam_dissolve_keeps_length_and_last_frame_is_taken(self):
        # 연결 지점 0.3초 디졸브: 길이는 두 부분 합 그대로, 지점 직후는 두 색이 섞인다.
        a, b = self.clip("a.mp4", "red"), self.clip("b.mp4", "blue")
        joined = self.tmp / "seam.mp4"
        quality.concat(self.ffmpeg, [a, b], joined)
        self.assertAlmostEqual(quality.duration(self.ffmpeg, joined), 4.0, delta=0.1)
        from io import BytesIO
        from PIL import Image
        mid = subprocess.run([self.ffmpeg, "-loglevel", "error", "-ss", "2.15", "-i", str(joined), "-frames:v", "1",
                              "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, check=True).stdout
        r, _, bl = Image.open(BytesIO(mid)).convert("RGB").getpixel((36, 64))
        self.assertTrue(r > 40 and bl > 40, (r, bl))
        with Image.open(BytesIO(quality.last_frame(self.ffmpeg, b))) as im:
            r, _, bl = im.convert("RGB").getpixel((36, 64))
        self.assertTrue(bl > 200 and r < 40)
        self.assertFalse(list(self.tmp.glob("*.last.png")))

    def test_steady_clip_passes_and_bad_ratio_warned(self):
        self.assertFalse(quality.check(self.ffmpeg, self.clip("s.mp4", "0x9080c0"))["warnings"])
        report = quality.check(self.ffmpeg, self.clip("w.mp4", "0x9080c0", size="128x128"))
        self.assertTrue(any("9:16" in w for w in report["warnings"]))


class FinalCheckTest(unittest.TestCase):
    """최종본(합성·내레이션 후) 검사와 1080p 유지."""

    def setUp(self):
        try:
            from app.video.overlay import tools
            self.ffmpeg, self.font = tools()
        except ValueError:
            self.skipTest("합성 도구 없음")
        self.tmp = Path(tempfile.mkdtemp())

    def clip(self, size="720x1280", d=20):
        out = self.tmp / f"{size}.mp4"
        subprocess.run([self.ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c=0x9080c0:s={size}:d={d}",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out)], check=True)
        return out

    def test_1080p_output_is_not_shrunk_and_layers_are_drawn_at_that_size(self):
        from io import BytesIO
        from PIL import Image
        from app.video import overlay
        buf = BytesIO()
        Image.new("RGB", (800, 800), (240, 235, 245)).save(buf, "PNG")
        card = overlay.end_card_layer(buf.getvalue(), 18, 21, scale=1.5)
        with Image.open(BytesIO(card[0])) as im:
            self.assertEqual(im.size, (1080, 1920))
        texts = overlay.end_text_layers("제품", "올리브영에서 만나보세요", self.font, 18, 21, scale=1.5)
        with Image.open(BytesIO(texts[0][0])) as im:
            self.assertEqual(im.width, 1080)
        self.assertEqual(texts[0][1], 150)
        video = self.clip()
        overlay.render(video, self.ffmpeg, [card, *texts], size=(1080, 1920))
        self.assertEqual(quality.video_size(self.ffmpeg, video), (1080, 1920))
        self.assertEqual(quality.final_check(self.ffmpeg, video, size=(1080, 1920), duration=20,
                                             layers=[card, *texts]), [])

    def test_final_problems_are_reported(self):
        from io import BytesIO
        from PIL import Image
        video = self.clip()
        buf = BytesIO()
        Image.new("RGBA", (720, 300)).save(buf, "PNG")
        low = (buf.getvalue(), 1100, 11, 17)            # 화면 밖으로 잘리고 아래 20%를 가림
        warnings = quality.final_check(
            self.ffmpeg, video, size=(1080, 1920), duration=20, layers=[low], voice=True,
            comparison=(16, 21), narration=[(3, 2.0, 2.0, 6), (6, 6.2, 5.0, 10)])
        text = " ".join(warnings)
        for part in ("기대 1080x1920", "음성 트랙 없음", "화면 밖", "비교 사진 노출 4.0초",
                     "1.0초 먼저", "다음 장면으로 1.2초"):
            self.assertIn(part, text)
