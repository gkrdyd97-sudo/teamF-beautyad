"""승인된 효능을 설명하는 20초 단일 영상의 컷 구성."""
import re

from app.shared.schemas import VerifiedFeature

# 고민 3 · 제품 소개 3 · 바르기 4 · 효능 7(10~17초, 비교 사진 11~17초 6초) · 미소→제품 3(마지막 2초 실제 제품 사진).
# 2초 컷은 끊겨 보여 없앴다. 10초가 컷 경계라 10초씩 나눠 생성할 수 있다. 효능·비교 시간을 늘렸다(12/28 리뷰).
DURATIONS = (3, 3, 4, 7, 3)
COMPARISON = re.compile(r"comparison:ad:(diagram|photo):([^\s]+):([0-9a-f]{64})")
LABELS = {"diagram": "개념 설명도 · 실제 사용 결과 아님", "photo": "사용 전후 사진 · 개인차 있음"}
# 비교 사진 속 문구는 코드로 검사할 수 없다. HITL 3에서 사람이 심의 기준으로 확인하도록 표시한다.
LEGAL_REVIEW = "비교 사진 속 문구 법률 검토 필요"
# 효능 장면(10~17초)과 첫 컷(고민) 동작. 바르는 부위(spot)는 제품에 맞춰 바뀐다(product_form).
# 피부가 눌렸다 돌아오는 변형은 영상 모델이 잘 못 만든다. 빛·표정·손 동작으로 보여준다.
# 'window light' 같은 장소 단어는 배경을 바꾸게 만든다(2차 시험 12~16초). 빛 방향만 말한다.
EFFECTS = ("탄력", "보습", "진정", "광채", "미백", "톤업", "주름", "모공", "자외선", "발색")
MOTIFS = {
    "탄력": "She lightly cups her {spot} with one palm and slowly tilts her face up; "
           "a soft highlight glides along the firm-looking contour.",
    "보습": "She gently touches her {spot}, revealing a dewy, hydrated-looking finish in soft daylight.",
    "진정": "She rests her palm lightly near her {spot}, then relaxes her expression.",
    "광채": "She turns slightly so a soft highlight travels along her {spot}.",
    "미백": "She turns toward the soft light, showing an even, bright-looking tone on her {spot}.",
    "톤업": "She turns toward the soft light, showing an even, bright-looking tone on her {spot}.",
    "주름": "She smiles naturally; the skin around her {spot} looks smooth in soft light.",
    "모공": "The camera slowly pushes in on her {spot}, showing a smooth-looking skin texture in soft light.",
    "자외선": "She tilts her face toward bright side light, comfortable and relaxed, without squinting.",
    "발색": "She smiles at the camera, showing the even color on her {spot}.",
}
# 부위별로 더 자연스러운 동작이 있는 경우만 따로 둔다.
AREA_MOTIFS = {
    ("lips", "보습"): "She presses her lips together softly, showing a moist, smooth-looking finish.",
    ("lips", "광채"): "She turns slightly so a soft highlight catches the glossy finish on her lips.",
    ("face", "광채"): "She turns slightly so a soft highlight travels along her right cheekbone.",
    ("face", "탄력"): ("She lightly cups her right cheek with her right palm and slowly tilts her face up; "
                     "a soft highlight glides along her firm right cheek contour."),
}
CONCERNS = {
    # 부위가 단수·복수(lips)로 바뀌어도 문법이 맞게 동사 없이 쓴다.
    "탄력": "as if checking the firmness of her {spot}", "보습": "as if concerned about dryness on her {spot}",
    "진정": "as if concerned about sensitivity on her {spot}", "광채": "as if concerned about dullness on her {spot}",
    "미백": "as if her skin tone looks uneven", "톤업": "as if her skin tone looks uneven",
    "주름": "as if noticing fine lines around her {spot}", "모공": "as if her pores look noticeable",
    "자외선": "squinting slightly at bright light", "발색": "as if concerned about pale color on her {spot}",
}
AREA_HOOKS = {
    ("face", "탄력"): ("She gently traces her right jawline with her right fingertips, eyes open, "
                     "with a slightly concerned look."),
}


def motif(name: str, form) -> str:
    return AREA_MOTIFS.get((form.area, name), MOTIFS[name]).format(spot=form.spot)


def hook(name: str, form) -> str:
    return AREA_HOOKS.get((form.area, name)) or (
        f"She lightly touches her {form.spot} with her right fingertips, eyes open, with a slightly concerned look, "
        + CONCERNS[name].format(spot=form.spot) + ".")


# 마지막 컷: 모델이 제품을 든 채 끝까지 미소. 제품 단독 장면은 편집에서 실제 사진으로 붙인다.
ENDING = "She keeps smiling softly at the camera, holding the product in her left hand beside her face."
# 컷마다 카메라 움직임 1개만. 대본 LLM이 컷마다 팬·슬라이드·푸시인을 제각각 넣어 흔들렸다(12/29 실제 대본 시험).
CAMERA = ("Static camera.", "Static camera.", "Static camera.", "Very slow, gentle push-in.", "Slow, gentle pull-back.")


def select_effect(features: list[VerifiedFeature]):
    """명시된 대표 효능 우선. 성분명·이미지·부정문에서 효능을 추측하지 않는다."""
    fallback = None
    for feature in features:
        match = re.fullmatch(r"(대표\s*효능\s*[:：]\s*)?(?:피부\s*|얼굴\s*|입술\s*|눈가\s*)?"
                             r"(탄력|보습|진정|광채|미백|톤업|주름|모공|자외선(?:\s*차단)?|발색)"
                             r"(?:\s*(?:케어|관리|효과))?[.]?", feature.claim.strip())
        if match:
            choice = (feature.feature_id, re.sub(r"\s*차단$", "", match[2]))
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


def apply_effect(plan, effect, comparison=None, form=None):
    """form: product_form.detect 결과. 없으면 용기·부위를 특정하지 않는 일반 연출."""
    from app.creative.product_form import detect
    form = form or detect("")
    feature_id, name = effect
    if plan.get("hero_feature_id") != feature_id:
        return ["승인된 시각화 대상과 대표 효능 ID 불일치"]
    if tuple(s.get("seconds") for s in plan.get("scenes", [])) != DURATIONS:
        return ["효능 시각화 컷 길이 오류: 3, 3, 4, 7, 3초 순서"]
    scenes = plan["scenes"]
    # 이 구성은 컷마다 동작을 코드가 정한다. 대본 LLM의 영어 화면 문장은 쓰지 않는다: 실제 대본 시험에서
    # 같은 컷 안에 라벨 방향·제품 위치(화장대)·동작이 우리 문장과 충돌했고 같은 동작이 두 번씩 들어갔다.
    # 사람이 HITL 3에서 보는 컷 설명도 실제로 만들 화면과 같게 바꾼다. 대사·자막은 LLM 것을 쓴다.
    fixed = [
        (hook(name, form), f"{name} 고민: 오른손 끝으로 {form.spot_ko} 쪽을 살짝 만진다"),
        (form.intro, "왼손으로 제품을 가슴 높이에 자연스럽게 들고 라벨을 정면으로 보여준다"),
        (form.apply, form.apply_ko),
        None,
        (ENDING, "왼손에 제품을 얼굴 옆에 든 채 카메라를 보며 미소 짓는다"),
    ]
    for scene, camera, item in zip(scenes, CAMERA, fixed):
        if item:
            scene["video_prompt"] = f"{item[0]} {camera}"
            scene["description"] = item[1]
    shot = scenes[3]
    shot.update(
        description=("10~17초 모델이 볼을 손으로 가볍게 감싸고 얼굴을 빛 쪽으로 들어 볼 윤곽을 따라 빛이 흐르는 모습"
                     if (form.area, name) == ("face", "탄력")
                     else f"10~17초 같은 모델의 얼굴을 유지하며 {form.spot_ko} 중심으로 {name} 표현"),
        # 바디 제품은 팔이 화면에 있어야 효능 동작이 보인다. 얼굴 클로즈업 대신 미디엄 샷.
        video_prompt=(("One continuous medium shot of the same model in the same background as the first frame, "
                       "her face and left forearm both in frame. " if form.area == "body" else
                       "One continuous close-up of the same model in the same background as the first frame, "
                       "full face centered and visible. ")
                      + motif(name, form) + f" {CAMERA[3]} Same face and lighting throughout. No cutaways or split screen."),
    )
    if comparison:
        kind = COMPARISON.fullmatch(comparison.image_id)[1]
        shot["description"] += (f" / 11~17초 전체 화면 유지, 얼굴 아래에 비교 원본을 겹침 [{comparison.image_id}] "
                                f"({LABELS[kind]}) ({LEGAL_REVIEW})")
        shot["video_prompt"] += (" Keep the portrait full bleed with her chin above the upper 60% line. "
                                 "No panels or borders. The comparison will be overlaid in editing.")
    return []
