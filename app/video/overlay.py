"""완료 영상에 자막·AI 표시·비교 사진을 합성한다. 영상을 다시 생성하지 않는다.

- 화면 1080x1920 기준이 아니라 받은 영상을 720x1280으로 맞춘 뒤 합성한다.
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

WIDTH, HEIGHT = 720, 1280
CAPTION_Y = 900          # 자막 띠 시작(아래 20% UI 영역 위)
CAPTION_H = 120
CARD_Y = 790             # 비교 사진 시작(턱 아래, 1020까지)
CARD_MAX = (456, 174)    # 비교 사진 최대 크기 → 카드 높이 230
AI_LABEL = "AI 생성 · 가상인물"
LABEL_Y = 70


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


def _wrap(draw, text, font, width):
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
    return lines[:2]


def text_png(text: str, font_path: str, size: int, height: int) -> bytes:
    from PIL import Image, ImageDraw, ImageFont
    font = ImageFont.truetype(font_path, size)
    image = Image.new("RGBA", (WIDTH, height))
    draw = ImageDraw.Draw(image)
    lines = _wrap(draw, text, font, WIDTH - 80)
    step = size + 10
    top = height // 2 - step * (len(lines) - 1) // 2
    for i, line in enumerate(lines):
        draw.text((WIDTH // 2, top + i * step), line, font=font, fill="white", anchor="mm",
                  stroke_width=3, stroke_fill="#151624")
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


def caption_layers(script, font, busy: tuple[int, int] | None = None):
    """자막(컷별)과 AI 표시(전체) 레이어. busy 구간(비교 사진 표시 중)에는 자막을 비운다."""
    layers = [(text_png(AI_LABEL, font, 26, 50), LABEL_Y, 0, script.duration_seconds)]
    for start, end, text in subtitles(script):
        spans = [(start, end)]
        if busy and start < busy[1] and busy[0] < end:
            spans = [(a, b) for a, b in ((start, busy[0]), (busy[1], end)) if b > a]
        png = text_png(text, font, 40, CAPTION_H)
        layers += [(png, CAPTION_Y, a, b) for a, b in spans]
    return layers


def render(path: Path, ffmpeg: str, layers) -> str:
    """layers: [(png bytes, y, 시작초, 끝초)]. 결과로 원본을 바꾸고 새 sha256을 돌려준다."""
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        root = Path(tmp)
        args = [ffmpeg, "-nostdin", "-loglevel", "error", "-i", str(path)]
        chain = [f"[0:v]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
                 f"crop={WIDTH}:{HEIGHT},setsar=1[v0]"]
        for i, (png, y, start, end) in enumerate(layers, 1):
            (root / f"{i}.png").write_bytes(png)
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
