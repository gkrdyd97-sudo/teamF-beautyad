"""생성 직후 원본 영상의 자동 품질 검사, 그리고 나눠 생성한 영상 연결.

검사는 합성(비교 사진·제품 화면·내레이션) 전 원본에 한다. 결과는 영상 옆 `<영상>.qa.json`에 남기고
HITL 4에서 사람이 볼 곳을 알려준다. 검사는 참고용이라 실패해도 영상 처리를 멈추지 않는다.

- 장면 끊김: 1/4초 간격 저해상도 흑백 프레임의 평균 밝기 차가 CUT보다 크면 끊김. 계획된 연결 지점(±0.5초)은 제외.
- 배경 변화: 위쪽 양 모서리(배경 자리)의 밝기가 첫 프레임보다 DRIFT 넘게 달라지면 경고(시험 영상 12~16초 배경 변경).
- 화면 비율: 9:16이 아니면 경고(시험 영상 684x1372).
얼굴 변화는 저해상도 밝기로는 믿을 만하게 잴 수 없어 검사하지 않는다(HITL 4에서 사람이 본다).
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

GRID_W, GRID_H, FPS = 36, 64, 4
CUT = 28      # 0~255 밝기 기준 평균 차
DRIFT = 22
CORNER = 8    # 위쪽 모서리 칸 크기(프레임 격자 기준)


def video_size(ffmpeg: str, path: Path) -> tuple[int, int]:
    err = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path)], capture_output=True, text=True, timeout=60).stderr
    match = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", err)
    if not match:
        raise ValueError("영상 크기를 읽지 못함")
    return int(match[1]), int(match[2])


def _frames(ffmpeg: str, path: Path) -> list[bytes]:
    raw = subprocess.run([ffmpeg, "-nostdin", "-loglevel", "error", "-i", str(path), "-vf",
                          f"fps={FPS},scale={GRID_W}:{GRID_H},format=gray", "-f", "rawvideo", "-"],
                         capture_output=True, check=True, timeout=180).stdout
    n = GRID_W * GRID_H
    return [raw[i:i + n] for i in range(0, len(raw) - n + 1, n)]


def _background(frame: bytes) -> float:
    cols = list(range(CORNER)) + list(range(GRID_W - CORNER, GRID_W))
    values = [frame[y * GRID_W + x] for y in range(CORNER) for x in cols]
    return sum(values) / len(values)


def check(ffmpeg: str, path: Path, planned_cuts: list[float] = (), extra: list[str] = ()) -> dict:
    """원본 영상 검사 결과. warnings가 있으면 recommend_regenerate=True."""
    warnings = list(extra)
    frames = _frames(ffmpeg, path)
    cuts = []
    for i in range(1, len(frames)):
        diff = sum(abs(a - b) for a, b in zip(frames[i], frames[i - 1])) / len(frames[i])
        t = i / FPS
        if diff > CUT and not any(abs(t - p) <= 0.5 for p in planned_cuts):
            cuts.append(round(t, 2))
    if cuts:
        warnings.append("계획에 없는 장면 끊김: " + ", ".join(f"{t:.1f}초" for t in cuts))
    base = _background(frames[0]) if frames else 0
    drift = [(i / FPS, abs(_background(f) - base)) for i, f in enumerate(frames)]
    worst = max(drift, key=lambda x: x[1], default=(0, 0))
    if worst[1] > DRIFT:
        warnings.append(f"{worst[0]:.1f}초 무렵 배경·화면 구성이 처음과 크게 다름(밝기 차 {worst[1]:.0f})")
    width, height = video_size(ffmpeg, path)
    if abs(width * 16 - height * 9) > 0.02 * height * 9:
        warnings.append(f"화면 비율 {width}x{height} (9:16 아님): 시작 이미지 비율 확인")
    return {"warnings": warnings, "unplanned_cuts": cuts, "max_background_change": round(worst[1], 1),
            "max_background_change_at": worst[0], "size": [width, height],
            "recommend_regenerate": bool(warnings)}


def write_report(path: Path, report: dict) -> Path:
    out = path.with_suffix(".qa.json")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


SEAM_FADE = 0.3   # 나눠 생성한 연결 지점 디졸브(초). 앞부분 마지막 프레임을 늘려 겹치므로 전체 길이는 그대로.


def duration(ffmpeg: str, path: Path) -> float:
    err = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path)], capture_output=True, text=True, timeout=60).stderr
    match = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err)
    if not match:
        raise ValueError("영상 길이를 읽지 못함")
    return int(match[1]) * 3600 + int(match[2]) * 60 + float(match[3])


def last_frame(ffmpeg: str, path: Path) -> bytes:
    """영상 마지막 프레임 PNG. 뒷부분 생성의 시작 이미지로 써서 연결 지점에서 자세가 튀지 않게 한다."""
    out = path.with_suffix(".last.png")
    try:
        subprocess.run([ffmpeg, "-nostdin", "-y", "-loglevel", "error", "-sseof", "-0.5", "-i", str(path),
                        "-update", "1", str(out)], check=True, timeout=120)
        data = out.read_bytes()
    finally:
        out.unlink(missing_ok=True)
    if not data:
        raise ValueError("마지막 프레임 추출 실패")
    return data


def concat(ffmpeg: str, parts: list[Path], out: Path, fade: float = SEAM_FADE) -> str:
    """나눠 만든 영상을 첫 영상 크기로 맞춰 이어 붙인다(소리 없이, 소리는 내레이션·음악으로 넣는다).
    연결 지점마다 fade초 디졸브: 앞부분 끝 프레임을 fade초 늘린 뒤 겹쳐서 길이는 각 부분 합과 같다."""
    width, height = video_size(ffmpeg, parts[0])
    args = [ffmpeg, "-nostdin", "-y", "-loglevel", "error"]
    chain = []
    for i, part in enumerate(parts):
        args += ["-i", str(part)]
        pad = f",tpad=stop_mode=clone:stop_duration={fade}" if fade and i < len(parts) - 1 else ""
        chain.append(f"[{i}:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
                     f"crop={width}:{height},setsar=1,fps=24,format=yuv420p{pad}[p{i}]")
    if fade and len(parts) > 1:
        label, offset = "p0", 0.0
        for i in range(1, len(parts)):
            offset += duration(ffmpeg, parts[i - 1])
            chain.append(f"[{label}][p{i}]xfade=transition=fade:duration={fade}:offset={offset:.3f}[x{i}]")
            label = f"x{i}"
        chain.append(f"[{label}]null[v]")
    else:
        chain.append("".join(f"[p{i}]" for i in range(len(parts))) + f"concat=n={len(parts)}:v=1:a=0[v]")
    tmp = out.with_suffix(".concat.mp4")
    subprocess.run(args + ["-filter_complex", ";".join(chain), "-map", "[v]", "-c:v", "libx264", "-crf", "16",
                           "-pix_fmt", "yuv420p", str(tmp)], check=True, timeout=300)
    tmp.replace(out)
    return hashlib.sha256(out.read_bytes()).hexdigest()


def has_audio(ffmpeg: str, path: Path) -> bool:
    err = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path)], capture_output=True, text=True, timeout=60).stderr
    return "Audio:" in err


def final_check(ffmpeg: str, path: Path, *, size: tuple[int, int] | None, duration: float,
                layers: list = (), narration: list = (), voice: bool = False,
                comparison: tuple[float, float] | None = None, min_comparison: float = 6.0) -> list[str]:
    """합성·내레이션까지 끝난 최종본 검사. 경고 문장 목록(비었으면 통과).

    size: 기대 출력 크기(합성했을 때). layers: [(png, y, 시작, 끝, ...)] 출력 좌표.
    narration: [(컷 시작, 말 시작, 말 길이, 다음 컷 시작)]. comparison: 비교 사진 표시 구간."""
    from io import BytesIO

    warnings = []
    width, height = video_size(ffmpeg, path)
    if size and (width, height) != tuple(size):
        warnings.append(f"최종 해상도 {width}x{height} (기대 {size[0]}x{size[1]})")
    if abs(width * 16 - height * 9) > 0.02 * height * 9:
        warnings.append(f"최종 화면 비율 {width}x{height} (9:16 아님)")
    err = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path)], capture_output=True, text=True, timeout=60).stderr
    match = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err)
    length = int(match[1]) * 3600 + int(match[2]) * 60 + float(match[3]) if match else 0
    if length < duration - 0.15:
        warnings.append(f"최종 길이 {length:.2f}초 (기대 {duration}초)")
    if voice and "Audio:" not in err:
        warnings.append("최종본에 음성 트랙 없음")
    try:
        from PIL import Image
        for layer in layers:
            png, y, start, end = layer[:4]
            with Image.open(BytesIO(png)) as im:
                w, h = im.size
            if y < 0 or y + h > height or w > width:
                warnings.append(f"{start}~{end}초 합성 이미지가 화면 밖으로 잘림(y {y}, 높이 {h})")
            if comparison and (start, end) == tuple(comparison) and y + h > 0.8 * height:
                warnings.append("비교 사진이 쇼츠 하단 버튼 영역(아래 20%)을 가림")
    except ImportError:
        pass
    if comparison:
        shown = min(comparison[1], length) - comparison[0]
        if shown < min_comparison:
            warnings.append(f"비교 사진 노출 {shown:.1f}초 (최소 {min_comparison}초)")
    for i, (scene, at, spoken, next_scene) in enumerate(narration, 1):
        if at < scene - 0.3:
            warnings.append(f"{i}번째 내레이션이 장면보다 {scene - at:.1f}초 먼저 시작")
        if at + spoken > next_scene + 0.7:
            warnings.append(f"{i}번째 내레이션이 다음 장면으로 {at + spoken - next_scene:.1f}초 넘어감")
    return warnings
