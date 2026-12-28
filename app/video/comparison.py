"""합본 비교 이미지 한 장을 재생성하지 않고 승인된 구간에 합성한다."""
import hashlib
import os
from io import BytesIO
from pathlib import Path

from app.creative.effects import COMPARISON, DURATIONS, comparison_for
from app.video.overlay import CARD_BOTTOM, CARD_MAX, WIDTH, tools

COMPARISON_WINDOW = (10, 14)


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
    return comparison_layer(content, kind)


def comparison_layer(content: bytes, kind: str):
    """비교 원본을 비율 유지해 줄인 카드 한 장(덧붙이는 문구 없음). 10~14초, 아래 UI 영역 위에 바닥을 맞춘다."""
    from PIL import Image, ImageOps

    tools()
    with Image.open(BytesIO(content), formats=["PNG", "JPEG"]) as source:
        photo = ImageOps.contain(ImageOps.exif_transpose(source).convert("RGBA"), CARD_MAX)
    card = Image.new("RGBA", (WIDTH, photo.height))
    card.alpha_composite(photo, (WIDTH // 2 - photo.width // 2, 0))
    out = BytesIO()
    card.save(out, "PNG")
    return (out.getvalue(), CARD_BOTTOM - photo.height, *COMPARISON_WINDOW)
