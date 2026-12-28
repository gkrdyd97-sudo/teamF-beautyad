"""승인된 효능을 설명하는 20초 단일 영상의 컷 구성."""
import re

from app.shared.schemas import VerifiedFeature

DURATIONS = (2, 2, 3, 9, 2, 2)
COMPARISON = re.compile(r"comparison:ad:(diagram|photo):([^\s]+):([0-9a-f]{64})")
LABELS = {"diagram": "개념 설명도 · 실제 사용 결과 아님", "photo": "사용 전후 사진 · 개인차 있음"}
NOTICE = "이해를 돕기 위한 연출 이미지"
MOTIFS = {
    "탄력": ("She gently presses one fingertip into her cheek, releases it at the midpoint, "
           "then withdraws her hand. Show the small indentation spring back naturally "
           "to the original smooth cheek contour in subtle slow motion."),
    "보습": "She pats her cheek gently, revealing a dewy finish in soft daylight.",
    "진정": "She rests her palm lightly against her cheek, then relaxes her expression.",
    "광채": "She turns slightly so a soft highlight travels along her cheekbone.",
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


def comparison_for(images, feature_id):
    for image in images:
        match = COMPARISON.fullmatch(image.image_id)
        if match and match[2] == feature_id and image.evidence_ids:
            return image
    return None


def apply_effect(plan, effect, comparison=None):
    feature_id, name = effect
    if plan.get("hero_feature_id") != feature_id:
        return ["승인된 시각화 대상과 대표 효능 ID 불일치"]
    if tuple(s.get("seconds") for s in plan.get("scenes", [])) != DURATIONS:
        return ["효능 시각화 컷 길이 오류: 2, 2, 3, 9, 2, 2초 순서"]
    shot = plan["scenes"][3]
    shot.update(
        description=("7~16초 모델이 볼을 살짝 누른 뒤 10~14초 사이 손을 떼고 피부가 제자리로 돌아오는 모습"
                     if name == "탄력" else f"7~16초 같은 모델의 얼굴을 유지하며 {name} 표현"),
        subtitle=NOTICE,
        video_prompt=("One continuous close-up of the same model, full face centered and visible. "
                      + MOTIFS[name] + " Keep her identity, facial geometry, skin texture and lighting constant. "
                      "No cutaways, diagrams, text, face lifting, retouching or split screen."),
    )
    if comparison:
        kind = COMPARISON.fullmatch(comparison.image_id)[1]
        shot["description"] += (f" / 10~14초 전체 화면 유지, 얼굴 아래에 배경 없이 사진과 글씨만 겹침 [{comparison.image_id}] "
                                f"({LABELS[kind]})")
        shot["video_prompt"] += (" Keep the portrait full bleed with her chin above the upper 60% line. "
                                 "No panels or borders. The comparison will be overlaid in editing.")
    return []
