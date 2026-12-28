"""완료 영상에 자막·AI 표시·비교 사진을 합성한다. 영상을 다시 생성하지 않는다.

- 위치는 720x1280 기준 좌표로 정하고, 출력 해상도(720p/1080p)에 맞춰 레이어를 그 크기로 직접 만든다.
- 쇼츠 앱 버튼이 덮는 아래 20%(y 1024 이상)와 맨 위 상태바는 피한다.
- 필요 도구(pillow, imageio-ffmpeg)는 공용 의존성을 바꾸지 않도록 `uv run --with`로 추가한다.
  도구가 없으면 제출 전에 실패시킨다(돈을 쓰기 전에 멈춘다).
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import tempfile
from io import BytesIO
from pathlib import Path

WIDTH, HEIGHT = 720, 1280   # 위치·크기 기준 좌표(720 기준). 실제 출력은 SIZES로 정하고 레이어를 그 배율로 만든다.
# 출력 해상도. 1080p로 생성한 영상을 720으로 줄이지 않는다(예전엔 합성 단계에서 항상 720x1280으로 줄었다).
# 레이어는 확대하지 않고 출력 크기로 직접 그려 글자가 흐려지지 않게 한다.
SIZES = {"720p": (720, 1280), "1080p": (1080, 1920)}
CAPTION_Y = 900          # 자막 띠 시작(아래 20% UI 영역 위)
CAPTION_H = 120
CARD_BOTTOM = 1020       # 비교 사진 바닥(아래 20% UI 영역 바로 위)
CARD_MAX = (680, 250)    # 비교 사진 최대 크기(문구 없이 사진만, 이전 456x174보다 크게)


def tools():
    """(ffmpeg 경로, PIL 모듈들, 폰트 경로). 없으면 ValueError."""
    try:
        from PIL import Image, ImageDraw, ImageFont  # noqa: F401
        from imageio_ffmpeg import get_ffmpeg_exe
    except ImportError as exc:
        raise ValueError("자막 합성 도구 필요: uv run --with pillow --with imageio-ffmpeg") from exc
    font = os.environ.get("TEAMF_KOREAN_FONT", "C:/Windows/Fonts/malgunbd.ttf")
    if not Path(font).exists():
        raise ValueError("한글 폰트 없음: TEAMF_KOREAN_FONT 지정 필요")
    return get_ffmpeg_exe(), font


def _lines(draw, text, font, width):
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=font) <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def _wrap(draw, text, font, width):
    return _lines(draw, text, font, width)[:2]


def fits(text: str, font_path: str, size: int) -> bool:
    """두 줄 안에 다 들어가는지. 넘치면 text_png가 셋째 줄부터 버린다(최종본 검사에서 경고)."""
    from PIL import Image, ImageDraw, ImageFont
    font = ImageFont.truetype(font_path, size)
    return len(_lines(ImageDraw.Draw(Image.new("RGBA", (1, 1))), text, font, WIDTH - 80)) <= 2


def text_png(text: str, font_path: str, size: int, height: int, fill: str = "white",
             stroke: str = "#151624", scale: float = 1.0) -> bytes:
    """scale: 출력 배율(1080p면 1.5). 기준 좌표의 크기에 곱해 출력 크기로 직접 그린다."""
    from PIL import Image, ImageDraw, ImageFont
    width, size, height = round(WIDTH * scale), round(size * scale), round(height * scale)
    font = ImageFont.truetype(font_path, size)
    image = Image.new("RGBA", (width, height))
    draw = ImageDraw.Draw(image)
    lines = _wrap(draw, text, font, width - round(80 * scale))
    step = size + round(10 * scale)
    top = height // 2 - step * (len(lines) - 1) // 2
    for i, line in enumerate(lines):
        draw.text((width // 2, top + i * step), line, font=font, fill=fill, anchor="mm",
                  stroke_width=round(3 * scale) if stroke else 0, stroke_fill=stroke)
    out = BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def subtitles(script) -> list[tuple[int, int, str]]:
    """대본 컷 설명의 '| 자막: …'을 (시작, 끝, 글자)로 꺼낸다."""
    t, result = 0, []
    for scene in script.scenes:
        text = scene.description.rsplit("| 자막:", 1)[1].strip() if "| 자막:" in scene.description else ""
        if text:
            result.append((t, t + scene.seconds, text))
        t += scene.seconds
    return result


def caption_layers(script, font, busy: tuple[int, int] | None = None, scale: float = 1.0):
    """컷별 자막 레이어. busy 구간(비교 사진 표시 중)에는 자막을 비운다."""
    # 실제 영상은 20.04초처럼 조금 길 수 있어 끝나는 표시는 1초 여유를 둔다(마지막 프레임 누락 방지).
    tail = script.duration_seconds + 1
    layers = []  # 화면 위 'AI 생성 · 가상인물' 표시는 팀 결정으로 넣지 않는다(12/28)
    for start, end, text in subtitles(script):
        end = tail if end == script.duration_seconds else end
        spans = [(start, end)]
        if busy and start < busy[1] and busy[0] < end:
            spans = [(a, b) for a, b in ((start, busy[0]), (busy[1], end)) if b > a]
        png = text_png(text, font, 40, CAPTION_H, scale=scale)
        layers += [(png, round(CAPTION_Y * scale), a, b) for a, b in spans]
    return layers


END_FADE = 0.4           # 제품 화면 전환 디졸브(초). 뚝 끊기지 않게.
END_TEXT_Y = (100, 190)  # 엔드카드 제품명·행동 유도 문구(위쪽, 제품을 가리지 않게)


def edge_color(photo) -> tuple[int, int, int]:
    """사진 가장자리(4px) 평균색. 배경색 추정에 쓴다."""
    from PIL import ImageStat
    w, h = photo.size
    edges = [photo.crop(box) for box in ((0, 0, w, 4), (0, h - 4, w, h), (0, 0, 4, h), (w - 4, 0, w, h))]
    return tuple(int(sum(ImageStat.Stat(e).mean[i] for e in edges) / 4) for i in range(3))


def end_text_layers(name: str, cta: str, font: str, start: float, end: float,
                    background=(255, 255, 255), scale: float = 1.0) -> list:
    """엔드카드 문구(제품명, 행동 유도). 제품 화면과 함께 서서히 나타난다.
    밝은 배경에는 진한 글자, 어두운 배경에는 흰 글자(테두리 없이 깔끔하게)."""
    light = sum(c * w for c, w in zip(background, (0.299, 0.587, 0.114))) > 140
    fill = "#2b2433" if light else "white"
    return [(text_png(name, font, 34, 90, fill, "", scale), round(END_TEXT_Y[0] * scale), start, end, END_FADE),
            (text_png(cta, font, 28, 50, fill, "", scale), round(END_TEXT_Y[1] * scale), start, end, END_FADE)]


def end_card_layer(content: bytes, start: int, end: int, scale: float = 1.0):
    """실제 제품 사진을 화면 전체(출력 크기)에 채운 마지막 장면. 영상 모델이 라벨을 다시 그리지 않게 한다."""
    WIDTH, HEIGHT = round(720 * scale), round(1280 * scale)   # 이 함수 안에서만 출력 크기
    from PIL import Image, ImageChops, ImageOps
    with Image.open(BytesIO(content), formats=["PNG", "JPEG", "WEBP"]) as source:
        photo = ImageOps.exif_transpose(source).convert("RGB")
    # 화면을 꽉 채운다(위아래 띠가 보이면 잘린 사진처럼 보였다, 12/28). 사진을 세로 화면 크기로 키우고,
    # 가장자리 색과 다른 부분(제품)의 중심에 맞춰 자른다. 제품이 잘리면 그만큼 덜 키운다.
    w, h = photo.size
    color = edge_color(photo)
    diff = ImageChops.difference(photo, Image.new("RGB", photo.size, color)).convert("L")
    box = diff.point(lambda v: 255 if v > 40 else 0).getbbox() or (0, 0, w, h)
    scale = max(WIDTH / w, HEIGHT / h)                      # 꽉 채우는 배율
    margin = round(40 * scale)
    fit = min((WIDTH - margin) / (box[2] - box[0]), (HEIGHT - margin) / (box[3] - box[1]))
    scale = min(scale, max(fit, min(WIDTH / w, HEIGHT / h)))  # 제품은 화면 안에
    big = photo.resize((round(w * scale), round(h * scale)), Image.LANCZOS)   # 비율 유지
    # 덜 키운 경우(제품이 화면보다 클 때)만 남는 칸을 가장자리 색으로 채운다.
    canvas = Image.new("RGB", (max(WIDTH, big.width), max(HEIGHT, big.height)), color)
    ox, oy = (canvas.width - big.width) // 2, (canvas.height - big.height) // 2
    canvas.paste(big, (ox, oy))
    cx, cy = ox + (box[0] + box[2]) / 2 * scale, oy + (box[1] + box[3]) / 2 * scale
    left = int(min(max(cx - WIDTH / 2, 0), canvas.width - WIDTH))
    top = int(min(max(cy - HEIGHT / 2, 0), canvas.height - HEIGHT))
    back = canvas.crop((left, top, left + WIDTH, top + HEIGHT))
    out = BytesIO()
    back.save(out, "PNG")
    return (out.getvalue(), 0, start, end)


def render(path: Path, ffmpeg: str, layers, size: tuple[int, int] = (WIDTH, HEIGHT)) -> str:
    """layers: [(png bytes, y, 시작초, 끝초[, 페이드인초])], y는 출력 좌표. size: 출력 크기(레이어와 같은 배율).
    결과로 원본을 바꾸고 새 sha256을 돌려준다. 원본 화질을 지키려고 한 번만 인코딩한다(crf 16)."""
    out_w, out_h = size
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        root = Path(tmp)
        args = [ffmpeg, "-nostdin", "-loglevel", "error", "-i", str(path)]
        chain = [f"[0:v]scale={out_w}:{out_h}:force_original_aspect_ratio=increase:flags=lanczos,"
                 f"crop={out_w}:{out_h},setsar=1[v0]"]
        for i, layer in enumerate(layers, 1):
            png, y, start, end = layer[:4]
            fade = layer[4] if len(layer) > 4 else 0
            (root / f"{i}.png").write_bytes(png)
            if fade:
                # 정지 이미지를 끝 시각까지 이어 붙여야 알파 페이드가 움직인다.
                args += ["-loop", "1", "-t", str(end), "-i", str(root / f"{i}.png")]
                chain.append(f"[{i}:v]format=rgba,fade=t=in:st={start}:d={fade}:alpha=1[l{i}]")
                chain.append(f"[v{i-1}][l{i}]overlay=0:{y}:shortest=1:enable='gte(t,{start})*lt(t,{end})'[v{i}]")
            else:
                args += ["-i", str(root / f"{i}.png")]
                chain.append(f"[v{i-1}][{i}:v]overlay=0:{y}:enable='gte(t,{start})*lt(t,{end})'[v{i}]")
        result = root / "result.mp4"
        subprocess.run(args + ["-filter_complex", ";".join(chain), "-map", f"[v{len(layers)}]",
                               "-map", "0:a?", "-c:a", "copy", "-c:v", "libx264", "-crf", "16",
                               "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(result)],
                       check=True, timeout=180)
        with result.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        result.replace(path)
        return digest
