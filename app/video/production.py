"""HITL 3에서 승인하는 제작 조건(내레이션·음악·자막)과 그 예상 크레딧. 공통 스키마는 바꾸지 않는다.

제작 조건은 승인 대본의 마지막 컷 설명에 태그로 들어간다. 대본 hash에 포함되므로
사람이 승인한 조건과 영상 서비스 설정이 다르면 비용을 쓰기 전에 멈춘다(조건 변경은 HITL 3 재승인).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

VIDEO_CREDITS_PER_SECOND = 2.5        # Kling 4.0, 720p
NARRATION_CREDITS_PER_LINE = 0.32     # Seed Audio 1.5 한 줄(12/29 거래 내역 실측)
MUSIC_CREDITS = 3.06                  # ElevenLabs Music 21초(12/29 거래 내역 실측)
VOICE_NAMES = {"c25f78a0-714e-42af-8da3-a399cef94968": "Hana"}
ENGINE_NAMES = {"seed_audio_1_5": "Seed Audio 1.5", "seed_audio": "Seed Audio 1.0"}
TAG = re.compile(r"\[production:([^\]]*)\]")


@dataclass(frozen=True)
class Production:
    voice: str | None
    engine: str
    music: bool
    captions: bool

    def tag(self) -> str:
        on = {True: "on", False: "off"}
        return (f"[production:voice={self.voice or 'none'};engine={self.engine if self.voice else 'none'};"
                f"music={on[self.music]};captions={on[self.captions]}]")

    def audio_credits(self, lines: int) -> float:
        return (lines * NARRATION_CREDITS_PER_LINE if self.voice else 0) + (MUSIC_CREDITS if self.music else 0)

    def estimate(self, seconds: int, lines: int, per_second: float = VIDEO_CREDITS_PER_SECOND) -> dict:
        """예상 크레딧. exact는 소수 그대로, total은 AdScript에 넣는 정수(올림)."""
        video, audio = seconds * per_second, self.audio_credits(lines)
        return {"video": round(video, 2), "narration": round(lines * NARRATION_CREDITS_PER_LINE, 2) if self.voice else 0,
                "music": MUSIC_CREDITS if self.music else 0, "exact": round(video + audio, 2),
                "total": math.ceil(round(video + audio, 2))}

    def summary(self, seconds: int, lines: int, per_second: float = VIDEO_CREDITS_PER_SECOND) -> str:
        """HITL 3 화면(컷 설명)에 그대로 보이는 사람용 설명."""
        e = self.estimate(seconds, lines, per_second)
        voice = (f"내레이션 {VOICE_NAMES.get(self.voice, self.voice)} · {ENGINE_NAMES.get(self.engine, self.engine)}"
                 if self.voice else "내레이션 없음")
        parts = [f"영상 {e['video']:g}({seconds}초×{per_second:g})"]
        if self.voice:
            parts.append(f"내레이션 {e['narration']:g}(최대 {lines}줄×{NARRATION_CREDITS_PER_LINE:g})")
        if self.music:
            parts.append(f"배경음악 {MUSIC_CREDITS:g}")
        return (f"제작 조건: {voice}, 배경음악 {'있음' if self.music else '없음'}, 자막 {'있음' if self.captions else '없음'} · "
                f"예상 크레딧 {' + '.join(parts)} = {e['exact']:g} → {e['total']} · "
                "근거: 12/29 거래 내역 실측 단가. 실제 비용은 제출 후 계정 거래 내역의 시간 구간 합계라 "
                "같은 계정의 다른 생성이 섞이면 달라질 수 있음")


def approved_tag(description: str) -> str | None:
    found = TAG.search(description)
    return found[0] if found else None
