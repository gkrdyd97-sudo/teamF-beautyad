"""승인된 효능을 설명하는 20초 단일 영상의 컷 구성."""
import re

from app.shared.schemas import VerifiedFeature

# 고민 3 · 제품 소개 3 · 바르기 4 · 효능 6(10~16초, 비교 사진 10~14초) · 미소→제품 4. 2초 컷은 끊겨 보여 없앴다.
DURATIONS = (3, 3, 4, 6, 4)
COMPARISON = re.compile(r"comparison:ad:(diagram|photo):([^\s]+):([0-9a-f]{64})")
LABELS = {"diagram": "개념 설명도 · 실제 사용 결과 아님", "photo": "사용 전후 사진 · 개인차 있음"}
NOTICE = "이해를 돕기 위한 연출 이미지"
MOTIFS = {
    # 피부가 눌렸다 돌아오는 변형은 영상 모델이 잘 못 만든다. 빛이 윤곽을 따라 흐르는 동작으로 보여준다.
    "탄력": ("She lightly cups her cheek with one palm and slowly lifts her face toward the window light; "
           "a soft highlight glides along her firm cheek contour."),
    "보습": "She pats her cheek gently, revealing a dewy finish in soft daylight.",
    "진정": "She rests her palm lightly against her cheek, then relaxes her expression.",
    "광채": "She turns slightly so a soft highlight travels along her cheekbone.",
}


# 바르는 컷: 초근접·두꺼운 흰 크림 대신 얼굴이 보이는 거리에서 얇게 펴 바르는 모습.
APPLY = ("Medium close-up with her whole face visible. She dots a pea-sized amount of cream on her cheek "
         "and blends it outward with two fingertips into a sheer, invisible finish within two seconds. "
         "No extreme macro, no thick white paste.")
# 마지막 컷: 미소 짓는 모델에서 제품으로 끝낸다(제품 사진이 있으면 end_image로 고정).
ENDING = "She smiles softly at the camera holding the product beside her face, then the shot settles on the product."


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
        return ["효능 시각화 컷 길이 오류: 3, 3, 4, 6, 4초 순서"]
    scenes = plan["scenes"]
    scenes[2]["video_prompt"] = f"{scenes[2]['video_prompt'].strip()} {APPLY}"
    scenes[4]["video_prompt"] = f"{scenes[4]['video_prompt'].strip()} {ENDING}"
    shot = scenes[3]
    shot.update(
        description=("10~16초 모델이 볼을 손으로 가볍게 감싸고 얼굴을 빛 쪽으로 들어 볼 윤곽을 따라 빛이 흐르는 모습"
                     if name == "탄력" else f"10~16초 같은 모델의 얼굴을 유지하며 {name} 표현"),
        subtitle=NOTICE,
        video_prompt=("One continuous close-up of the same model, full face centered and visible. "
                      + MOTIFS[name] + " Keep her identity, facial geometry, skin texture and lighting constant. "
                      "No cutaways, diagrams, text, face lifting, retouching or split screen."),
    )
    if comparison:
        kind = COMPARISON.fullmatch(comparison.image_id)[1]
        shot["description"] += (f" / 10~14초 전체 화면 유지, 얼굴 아래에 비교 원본을 겹침 [{comparison.image_id}] "
                                f"({LABELS[kind]})")
        shot["video_prompt"] += (" Keep the portrait full bleed with her chin above the upper 60% line. "
                                 "No panels or borders. The comparison will be overlaid in editing.")
    return []
