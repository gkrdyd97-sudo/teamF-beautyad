"""승인된 효능을 설명하는 20초 단일 영상의 컷 구성."""
import re

from app.shared.schemas import VerifiedFeature

DURATIONS = (3, 3, 4, 5, 3, 2)
NOTICE = "이해를 돕기 위한 연출 이미지"
MOTIFS = {
    "탄력": "A gently sagging elastic mesh springs back to a taut, level surface.",
    "보습": "Dew beads gather into a translucent veil on a textured glass surface.",
    "진정": "Warm red light over rippled silk slowly settles into cool, still light.",
    "광채": "A soft highlight sweeps across a curved satin surface.",
}


def select_effect(features: list[VerifiedFeature]):
    """명시된 대표 효능 우선. 성분명·이미지·부정문에서 효능을 추측하지 않는다."""
    fallback = None
    for feature in features:
        match = re.fullmatch(r"(대표\s*효능\s*[:：]\s*)?(?:피부\s*|얼굴\s*)?"
                             r"(탄력|보습|진정|광채)(?:\s*(?:케어|관리))?[.]?", feature.claim.strip())
        if match:
            choice = (feature.feature_id, match[2])
            if match[1]:
                return choice
            fallback = fallback or choice
    return fallback


def apply_effect(plan, effect):
    feature_id, name = effect
    if plan.get("hero_feature_id") != feature_id:
        return ["승인된 시각화 대상과 대표 효능 ID 불일치"]
    if tuple(s.get("seconds") for s in plan.get("scenes", [])) != DURATIONS:
        return ["효능 시각화 컷 길이 오류: 3, 3, 4, 5, 3, 2초 순서"]
    shot = plan["scenes"][3]
    shot.update(
        description=f"{name} 개념을 보여주는 추상 모형. 편집 시 5초 내내 안내 자막 표시",
        subtitle=NOTICE,
        video_prompt=("Hard cut to a standalone abstract studio animation. " + MOTIFS[name] +
                      " No people, real tissue, clinical measurements, product or text. "
                      "Cut back to the same model with unchanged facial features and skin texture."),
    )
    return []
