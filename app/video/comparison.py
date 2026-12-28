"""합본 비교 이미지 한 장을 재생성하지 않고 승인된 구간에 합성한다."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

from app.creative.effects import COMPARISON, DURATIONS, LABELS, NOTICE, comparison_for


def prepare_comparison(request, directory):
    script = request.approved_script.script
    if not any("[comparison:" in scene.description for scene in script.scenes):
        return None
    if tuple(s.seconds for s in script.scenes) != DURATIONS or script.aspect_ratio != "9:16":
        raise ValueError("비교 컷 시간 또는 비율 불일치")
    matches = [im for im in request.verified_images
               if COMPARISON.fullmatch(im.image_id) and f"[{im.image_id}]" in script.scenes[3].description]
    if len(matches) != 1:
        raise ValueError("승인한 비교 이미지가 필요합니다")
    image = matches[0]
    kind, feature, digest = COMPARISON.fullmatch(image.image_id).groups()
    if (feature not in script.used_feature_ids or not comparison_for(matches, feature)
            or image.image_url == request.reference_image_url):
        raise ValueError("비교 자료의 승인 특징 또는 이미지 불일치")
    # 임의의 외부 URL을 요청하지 않고, 원본 해시가 일치하는 로컬 파일만 허용한다.
    asset = Path(os.environ.get("TEAMF_COMPARISON_DIR", "data/comparisons")) / digest
    content = asset.read_bytes()
    if hashlib.sha256(content).hexdigest() != digest:
        raise ValueError("비교 원본 해시 불일치")
    from PIL import Image, ImageDraw, ImageFont, ImageOps
    from io import BytesIO
    from imageio_ffmpeg import get_ffmpeg_exe

    ffmpeg = get_ffmpeg_exe()
    font = ImageFont.truetype(os.environ.get("TEAMF_KOREAN_FONT", "C:/Windows/Fonts/malgunbd.ttf"), 29)
    with Image.open(BytesIO(content), formats=["PNG", "JPEG"]) as source:
        photo = ImageOps.contain(ImageOps.exif_transpose(source).convert("RGBA"), (456, 282))
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        card = Image.new("RGBA", (720, 56 + photo.height))
        card.alpha_composite(photo, (360-photo.width//2, 56))
        style = dict(font=font, fill="white", anchor="mm", stroke_width=2, stroke_fill="#151624")
        ImageDraw.Draw(card).text((360, 25), LABELS[kind], **style)
        card.save(Path(tmp)/"card.png")
        note = Image.new("RGBA", (720, 92))
        ImageDraw.Draw(note).text((360, 46), NOTICE, **style)
        note.save(Path(tmp)/"note.png")
        return ffmpeg, (Path(tmp)/"card.png").read_bytes(), (Path(tmp)/"note.png").read_bytes()


def render_comparison(path, overlay):
    ffmpeg, card, note = overlay
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        root = Path(tmp)
        (root/"card.png").write_bytes(card)
        (root/"note.png").write_bytes(note)
        result = root/"result.mp4"
        filters = ("[0:v]scale=720:1280:force_original_aspect_ratio=increase,"
                   "crop=720:1280,setsar=1[base];"
                   "[base][2:v]overlay=0:1090:enable='gte(t,7)*lt(t,10)+gte(t,14)*lt(t,16)'[marked];"
                   "[marked][1:v]overlay=0:832:enable='gte(t,10)*lt(t,14)'[out]")
        subprocess.run([ffmpeg, "-nostdin", "-loglevel", "error", "-i", str(path),
                        "-i", str(root/"card.png"), "-i", str(root/"note.png"),
                        "-filter_complex", filters, "-map", "[out]", "-map", "0:a?",
                        "-c:a", "copy", "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p",
                        "-movflags", "+faststart", str(result)], check=True, timeout=180)
        with result.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        result.replace(path)
        return digest
