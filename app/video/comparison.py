"""합본 비교 이미지 한 장을 재생성하지 않고 승인된 구간에 합성한다."""
import hashlib
import os
from io import BytesIO
from pathlib import Path

from app.creative.effects import COMPARISON, DURATIONS, comparison_for
from app.video.overlay import CARD_BOTTOM, CARD_MAX, WIDTH, tools

# 효능 장면(10~17초) 안 11~17초, 6초. 원본의 글자를 읽을 시간(4초는 짧았다는 리뷰 반영, 12/28).
COMPARISON_WINDOW = (11, 17)


def prepare_comparison(request, directory, scale: float = 1.0):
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
    return comparison_layer(content, kind, scale)


def comparison_layer(content: bytes, kind: str, scale: float = 1.0):
    """비교 원본을 비율 유지해 줄인 카드 한 장(덧붙이는 문구 없음). 11~17초, 아래 UI 영역 위에 바닥을 맞춘다.
    scale: 출력 배율(1080p면 1.5)."""
    from PIL import Image, ImageOps

    tools()
    with Image.open(BytesIO(content), formats=["PNG", "JPEG"]) as source:
        photo = ImageOps.exif_transpose(source).convert("RGBA")
    box = (round(CARD_MAX[0] * scale), round(CARD_MAX[1] * scale))
    ratio = min(box[0] / photo.width, box[1] / photo.height)
    photo = photo.resize((round(photo.width * ratio), round(photo.height * ratio)), Image.LANCZOS)
    width = round(WIDTH * scale)
    card = Image.new("RGBA", (width, photo.height))
    card.alpha_composite(photo, (width // 2 - photo.width // 2, 0))
    out = BytesIO()
    card.save(out, "PNG")
    return (out.getvalue(), round(CARD_BOTTOM * scale) - photo.height, *COMPARISON_WINDOW)
