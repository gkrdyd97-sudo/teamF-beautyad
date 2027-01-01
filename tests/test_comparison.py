import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from app.creative.effects import DURATIONS
from app.video.comparison import prepare_comparison
from app.video.overlay import render, tools
from tests.test_video_service import make_request


def comparison_request(digest):
    request = make_request()
    image_id = "comparison:ad:diagram:F1:" + digest
    image = request.verified_images[0].model_copy(update={
        "image_id": image_id, "image_url": "https://example.com/card.png", "evidence_ids": ["E2"]})
    request.verified_images.append(image)
    script = request.approved_script.script
    script.scenes = [script.scenes[0].model_copy(update={"seconds": s}) for s in DURATIONS]
    script.scenes[3].description = f"[{image_id}]"
    return request


class ComparisonTest(unittest.TestCase):
    def test_tampered_image_blocked_before_generation(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"TEAMF_COMPARISON_DIR": tmp}):
            digest = "a"*64
            (Path(tmp)/digest).write_bytes(b"wrong")
            with self.assertRaisesRegex(ValueError, "해시"):
                prepare_comparison(comparison_request(digest), Path(tmp))

    @unittest.skipUnless(importlib.util.find_spec("imageio_ffmpeg") and importlib.util.find_spec("PIL")
                         and Path(os.getenv("TEAMF_KOREAN_FONT", "C:/Windows/Fonts/malgunbd.ttf")).exists(),
                         "optional video editing dependencies")
    def test_original_card_only_between_eleven_and_seventeen(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"TEAMF_COMPARISON_DIR": tmp}):
            root = Path(tmp)
            png = root / "fixture.png"
            Image.new("RGB", (240, 120), "red").save(png)
            digest = hashlib.sha256(png.read_bytes()).hexdigest()
            png.rename(root / digest)
            card = prepare_comparison(comparison_request(digest), root)
            self.assertEqual(card[1:], (770, 11, 17))  # 바닥 1020에 맞춤
            ffmpeg = tools()[0]
            video = root / "test.mp4"
            ff = [ffmpeg, "-loglevel", "error"]
            subprocess.run(ff + ["-f", "lavfi", "-i", "color=blue:s=180x320:r=2:d=20", str(video)], check=True)
            self.assertEqual(render(video, ffmpeg, [card]), hashlib.sha256(video.read_bytes()).hexdigest())
            def pixel(x, y):
                return subprocess.check_output(ff + ["-i", str(video), "-vf", f"crop=2:2:{x}:{y},scale=1:1",
                                                     "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
            self.assertTrue(all(blue > 180 for blue in pixel(360, 640)[2::3]))   # 얼굴 영역은 가리지 않음
            self.assertTrue(all(blue > 180 for blue in pixel(360, 1100)[2::3]))  # 아래 20% UI 영역 비움
            self.assertEqual([i/2 for i, red in enumerate(pixel(360, 950)[::3]) if red > 180],
                             [11 + i / 2 for i in range(12)])  # 11~17초, 6초
