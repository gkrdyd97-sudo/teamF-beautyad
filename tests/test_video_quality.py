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

    def test_steady_clip_passes_and_bad_ratio_warned(self):
        self.assertFalse(quality.check(self.ffmpeg, self.clip("s.mp4", "0x9080c0"))["warnings"])
        report = quality.check(self.ffmpeg, self.clip("w.mp4", "0x9080c0", size="128x128"))
        self.assertTrue(any("9:16" in w for w in report["warnings"]))
