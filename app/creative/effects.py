"""승인된 효능을 설명하는 20초 단일 영상의 컷 구성."""
import re

from app.shared.schemas import VerifiedFeature

# 고민 3 · 제품 소개 3 · 바르기 4 · 효능 6(10~16초, 비교 사진 10~14초) · 미소→제품 4. 2초 컷은 끊겨 보여 없앴다.
DURATIONS = (3, 3, 4, 6, 4)
COMPARISON = re.compile(r"comparison:ad:(diagram|photo):([^\s]+):([0-9a-f]{64})")
LABELS = {"diagram": "개념 설명도 · 실제 사용 결과 아님", "photo": "사용 전후 사진 · 개인차 있음"}
# 비교 사진 속 문구는 코드로 검사할 수 없다. HITL 3에서 사람이 심의 기준으로 확인하도록 표시한다.
LEGAL_REVIEW = "비교 사진 속 문구 법률 검토 필요"
MOTIFS = {
    # 피부가 눌렸다 돌아오는 변형은 영상 모델이 잘 못 만든다. 빛이 윤곽을 따라 흐르는 동작으로 보여준다.
    # 'window light' 같은 장소 단어는 배경을 바꾸게 만든다(2차 시험 12~16초). 빛 방향만 말한다.
    "탄력": ("She lightly cups her cheek with one palm and slowly tilts her face up; "
           "a soft highlight glides along her firm cheek contour."),
    "보습": "She pats her cheek gently, revealing a dewy finish in soft daylight.",
    "진정": "She rests her palm lightly against her cheek, then relaxes her expression.",
    "광채": "She turns slightly so a soft highlight travels along her cheekbone.",
}


# 첫 컷(훅): 효능별 고민을 표정과 동작으로 첫 프레임부터 보여준다(시험에서 눈 감고 웃는 첫 장면은 고민이 안 보였다).
HOOKS = {
    "탄력": "She gently traces her jawline with her fingertips, eyes open, with a slightly concerned look.",
    "보습": "She touches her cheek with her fingertips and frowns slightly as if her skin feels dry.",
    "진정": "She lightly touches a flushed cheek, eyes open, looking a little uncomfortable.",
    "광채": "She tilts her face toward the camera and looks at her skin with a slightly dissatisfied look.",
}

# 바르는 컷: 초근접·두꺼운 흰 크림 대신 얼굴이 보이는 거리에서 얇게 펴 바르는 모습.
APPLY = ("Medium close-up with her whole face visible. She squeezes a pea-sized amount of cream from the tube "
         "onto her index fingertip, lowers the tube out of frame, then dots the cream on her cheek and blends it "
         "outward with her fingertips into a sheer, invisible finish. Never apply with the tube tip; "
         "no extreme macro, no thick white paste.")
# 제품 소개 컷: 2차 시험 4~6초에 튜브를 턱 앞에서 집게처럼 잡는 어색한 손이 나왔다. 가슴 높이에서 편하게 든다.
INTRO = ("She holds the tube upright in one relaxed hand at chest height, label facing the camera, "
         "natural grip with all five fingers, hand away from her chin and lips; no pinching or twisting.")
# 마지막 컷: 모델이 제품을 든 채 끝까지 미소. 제품 단독 장면은 편집에서 실제 사진으로 붙인다.
ENDING = "She keeps smiling softly at the camera, holding the product beside her face until the end."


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
    scenes[0]["video_prompt"] = f"{scenes[0]['video_prompt'].strip()} {HOOKS[name]}"
    scenes[1]["video_prompt"] = f"{scenes[1]['video_prompt'].strip()} {INTRO}"
    scenes[2]["video_prompt"] = f"{scenes[2]['video_prompt'].strip()} {APPLY}"
    scenes[4]["video_prompt"] = f"{scenes[4]['video_prompt'].strip()} {ENDING}"
    shot = scenes[3]
    shot.update(
        description=("10~16초 모델이 볼을 손으로 가볍게 감싸고 얼굴을 빛 쪽으로 들어 볼 윤곽을 따라 빛이 흐르는 모습"
                     if name == "탄력" else f"10~16초 같은 모델의 얼굴을 유지하며 {name} 표현"),
        video_prompt=("One continuous close-up of the same model in the same background as the first frame, "
                      "full face centered and visible. "
                      + MOTIFS[name] + " Keep her identity, facial geometry, skin texture and lighting constant. "
                      "No cutaways, diagrams, text, face lifting, retouching or split screen."),
    )
    if comparison:
        kind = COMPARISON.fullmatch(comparison.image_id)[1]
        shot["description"] += (f" / 10~14초 전체 화면 유지, 얼굴 아래에 비교 원본을 겹침 [{comparison.image_id}] "
                                f"({LABELS[kind]}) ({LEGAL_REVIEW})")
        shot["video_prompt"] += (" Keep the portrait full bleed with her chin above the upper 60% line. "
                                 "No panels or borders. The comparison will be overlaid in editing.")
    return []
