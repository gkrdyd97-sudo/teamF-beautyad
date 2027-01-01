"""완료 영상에 여성 내레이션을 입힌다(자막 대신). 영상을 다시 생성하지 않는다.

- 내레이션 문장: 승인 대본의 script(컷별 narration을 ' / '로 이은 것)를 컷 순서대로 나눈다. 스키마 변경 없음.
- 음성: Higgsfield `generate_audio`(Seed Audio 1.0, 프리셋 여성 음성). 한 줄에 약 0.2크레딧(2026-12-28 견적).
- 배치: 각 줄의 앞뒤 무음을 잘라 컷 시작에 맞추고, 앞 줄과 겹치면 뒤로 민다. 영상 길이를 넘으면 멈춘다.
- 영상의 원래 소리(Kling 생성음)는 쓰지 않고 내레이션으로 바꾼다.
"""
from __future__ import annotations

import hashlib
import re
import subprocess
import wave
from pathlib import Path

from app.shared.schemas import AdScript

# 차분한 여성 프리셋(Hana). Seed Audio 1.5와 함께 써서 한국어가 자연스러운 것으로 선택(12/28).
DEFAULT_VOICE = "c25f78a0-714e-42af-8da3-a399cef94968"
SPEECH_RATE = -12          # 기본보다 조금 느리게(차분하게)
LEAD, GAP = 0.2, 0.2       # 컷 시작 후 여유, 줄 사이 최소 간격(초)
LETTERS = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                   "에이 비 씨 디 이 에프 지 에이치 아이 제이 케이 엘 엠 엔 오 피 큐 알 에스 티 유 브이 더블유 엑스 와이 지".split()))


def spoken(text: str) -> str:
    """'PDLLA'처럼 대문자 약어를 한 글자씩 읽게 바꾼다(피디엘엘에이)."""
    return re.sub(r"[A-Z]{2,}", lambda m: "".join(LETTERS[c] for c in m[0]), text)


def narration_lines(script: AdScript) -> list[tuple[int, str]]:
    """(컷 시작 초, 읽을 문장). 빈 줄은 건너뛴다."""
    parts = [p.strip() for p in script.script.split(" / ")]
    if len(parts) != len(script.scenes):
        raise ValueError("내레이션 줄 수가 컷 수와 다름")
    lines, start = [], 0
    for scene, text in zip(script.scenes, parts):
        if text:
            lines.append((start, spoken(text)))
        start += scene.seconds
    return lines


# 음성 엔진별 요청. Seed Audio 1.0은 한국어가 어색해, 후보 5개를 들어 보고 Seed Audio 1.5를 기본으로 정했다.
ENGINES = {
    "seed_audio": lambda text, voice: {"model": "seed_audio", "prompt": text, "voice_type": "preset",
                                       "voice_id": voice, "speech_rate": SPEECH_RATE, "format": "wav",
                                       "sample_rate": 44100},
    "minimax": lambda text, voice: {"model": "text2speech_v2", "variant": "minimax", "prompt": text,
                                    "voice_type": "preset", "voice_id": voice},
    "elevenlabs": lambda text, voice: {"model": "text2speech_v2", "variant": "elevenlabs", "prompt": text,
                                       "voice_type": "preset", "voice_id": voice},
    "qwen": lambda text, voice: {"model": "qwen_audio_tts", "prompt": text, "voice_type": "preset",
                                 "voice_id": voice, "language": "ko", "format": "wav",
                                 "instruction": "차분하고 부드러운 한국어 여성 내레이션, 천천히"},
    "seed_audio_1_5": lambda text, voice: {"model": "seed_audio_1_5", "prompt": text, "voice_type": "preset",
                                           "voice_id": voice, "format": "wav", "sample_rate": 44100,
                                           # 12/28: 이 지시 없이 5줄 중 2줄에 배경음악이 섞여 나왔다.
                                           "voice_style": ("calm, soft, native Korean female narrator; "
                                                           "dry voice only, no background music, no sound effects")},
}
DEFAULT_ENGINE = "seed_audio_1_5"  # 12/28 후보 5개 중 팀 선택(가장 자연스러운 한국어)


def tts_params(text: str, voice_id: str = DEFAULT_VOICE, engine: str = DEFAULT_ENGINE) -> dict:
    if engine not in ENGINES:
        raise ValueError(f"지원하지 않는 음성 엔진: {engine}")
    return {**ENGINES[engine](text, voice_id), "use_unlim": False}


# 배경음악: 처음부터 끝까지 한 곡을 낮게 깔고, 내레이션이 나올 때 더 줄인다(사이드체인).
MUSIC_PROMPT = ("Soft, calm, minimal piano and warm pads for a premium Korean skincare commercial, "
                "gentle and clean, no vocals")
MUSIC_VOLUME = 0.22


def music_params(duration: int) -> dict:
    """ElevenLabs Music v2.5, 보컬 없음, 영상보다 1초 길게(약 3크레딧/21초, 12/28 견적)."""
    return {"model": "elevenlabs_music_v2_5", "prompt": MUSIC_PROMPT, "duration": duration + 1,
            "force_instrumental": True, "use_unlim": False}


def schedule(starts: list[float], lengths: list[float], total: float) -> list[float]:
    """각 줄의 시작 시각. 컷 시작+LEAD 이후, 앞 줄 끝+GAP 이후.
    영상 끝을 넘으면 여유를 줄여 다시 맞추고(0.1초 간격, 컷 시작보다 최대 0.5초 먼저), 그래도 넘으면 ValueError."""
    for lead, gap in ((LEAD, GAP), (-0.5, 0.1)):
        out, end = [], 0.0
        for start, length in zip(starts, lengths):
            at = max(start + lead, end + gap if out else 0, 0)
            end = at + length
            out.append(round(at, 3))
        if end <= total:
            return out
    raise ValueError(f"내레이션이 영상보다 김({end:.1f}초 > {total}초): 문장을 줄일 것")


def prepare_clip(ffmpeg: str, src: Path, dst: Path) -> float:
    """앞뒤 무음을 잘라 모노 44.1kHz wav로 저장하고 길이(초)를 돌려준다."""
    trim = "silenceremove=start_periods=1:start_threshold=-40dB"
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", str(src), "-af",
                    f"{trim},areverse,{trim},areverse", "-ac", "1", "-ar", "44100", str(dst)],
                   check=True, timeout=60)
    with wave.open(str(dst)) as w:
        return w.getnframes() / w.getframerate()


def mix(path: Path, ffmpeg: str, clips: list[tuple[Path, float]], music: Path | None = None,
        duration: float | None = None) -> str:
    """영상 소리를 내레이션(+처음부터 깔리는 배경음악)으로 바꿔 덮어쓰고 sha256을 돌려준다.
    화면은 다시 인코딩하지 않는다. 음악은 0초부터 시작해 끝에서 1.5초 페이드아웃, 말할 때 자동으로 줄어든다."""
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-i", str(path)]
    parts = []
    for i, (clip, at) in enumerate(clips, start=1):
        cmd += ["-i", str(clip)]
        ms = int(at * 1000)
        parts.append(f"[{i}:a]aformat=sample_rates=44100:channel_layouts=mono,adelay={ms}|{ms}[a{i}]")
    labels = "".join(f"[a{i}]" for i in range(1, len(clips) + 1))
    parts.append(f"{labels}amix=inputs={len(clips)}:normalize=0,apad[voice]")
    if music is not None:
        if duration is None:
            raise ValueError("배경음악에는 영상 길이 필요")
        m = len(clips) + 1
        cmd += ["-i", str(music)]
        fade = max(duration - 1.5, 0)
        parts += ["[voice]asplit=2[v1][key]",
                  f"[{m}:a]aformat=sample_rates=44100:channel_layouts=mono,atrim=0:{duration},"
                  f"afade=t=in:d=0.3,afade=t=out:st={fade}:d=1.5,volume={MUSIC_VOLUME}[bed]",
                  "[bed][key]sidechaincompress=threshold=0.02:ratio=6:attack=20:release=400[ducked]",
                  "[v1][ducked]amix=inputs=2:normalize=0:duration=first[mixed]"]
        last = "mixed"
    else:
        last = "voice"
    graph = ";".join(parts) + f";[{last}]loudnorm=I=-16:TP=-1.5,apad[aout]"
    tmp = path.with_suffix(".voice.mp4")
    if duration is None:
        from app.video.quality import duration as probe
        duration = probe(ffmpeg, path)
    # 끝은 영상 길이로 직접 자른다. 끝없는 음성(apad)에 -shortest를 쓰면 Windows ffmpeg 7.1에서
    # 화면 복사 스트림이 끝나도 멈추지 않는다(12/29 이 PC에서 재현, 300초 시간 초과).
    cmd += ["-filter_complex", graph, "-map", "0:v", "-map", "[aout]", "-c:v", "copy",
            "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-t", f"{duration:.3f}", str(tmp)]
    try:
        subprocess.run(cmd, check=True, timeout=300)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return hashlib.sha256(path.read_bytes()).hexdigest()
