"""B 담당: HITL 2 승인 특징·이미지로 광고 대본, 콘티, 영상 프롬프트를 만든다.

- LLM 호출은 주입 가능한 함수(`llm`)로 분리했다. 기본값은 OpenAI Responses API(httpx)이며
  OPENAI_API_KEY는 환경변수에서만 읽는다. 테스트는 가짜 함수를 넣어 외부 호출 없이 돈다.
- LLM이 만든 문장은 그대로 믿지 않는다. `validate_plan`이 승인 특징 연결, 금지 표현,
  컷 길이, 영상 프롬프트 언어를 결정론적으로 검사한다. 최종 판단은 HITL 3의 사람.
- 영상 생성은 호출하지 않는다.
"""
from __future__ import annotations

import json
import math
import os
import re
from collections.abc import Callable
from typing import Any

import httpx

from app.creative.effects import DURATIONS, apply_effect, comparison_for, select_effect
from app.creative.product_form import detect as detect_form
from app.shared.schemas import AdScript, Product, Scene, VerifiedFeature, VerifiedImage
from app.video.production import Production
from app.video.service import check_production

LlmFn = Callable[[str, str], dict[str, Any]]

# 모든 컷에 붙는 공통 화면 문장. 컷마다 화면 느낌을 맞춘다.
LOOK = ("Photorealistic K-beauty commercial, natural skin texture with visible pores, "
        "satin healthy finish, soft diffused daylight, 85mm lens, "
        "shallow depth of field, vertical 9:16, frontal to three-quarter angles only, no full profile")

# 화장품 광고에서 쓰면 안 되는 표현(의약품 오인, 효과 보장, 경험담, 비교). 대본·자막·훅에 적용.
BANNED_PHRASES = (
    "치료", "재생", "완치", "처방", "의약", "약효", "염증", "여드름", "아토피", "피부염",
    "100%", "완벽", "영구", "부작용 없", "즉시 효과", "기적", "최고", "1위",
    "제가 써", "써봤", "사용해 봤", "사용해봤", "직접 써", "사용 전후", "before", "after",
    # 피부 구조 변화·시술 대체로 읽히는 표현(의약품 오인, 기능성 범위 초과)
    "피부 구조", "무너진", "꺼진", "콜라겐 채", "콜라겐 생성", "콜라겐 증가", "볼륨 채", "볼륨을 채",
    "리프팅 효과", "시술", "필러", "주사",
)
# 기능성 인증 근거가 승인 특징에 있을 때만 허용되는 표현.
CERTIFIED_ONLY = ("미백", "주름", "자외선")
# 음성(Hana, Seed Audio 1.5) 한 줄 0.32 × 컷 5개 ≈ 1.6, 배경음악(ElevenLabs Music) ≈ 3.06 (12/29 거래 내역).
# 여유를 두어 6크레딧. 음성을 켜면 20초 영상 예상은 50 + 6 = 56크레딧이다.
AUDIO_CREDITS = 6
# '개선'은 식약처 기능성 화장품(주름 개선 등)이면 쓸 수 있다. 기능성 인증 근거가 승인 특징에 있을 때만 허용한다.
IMPROVE, FUNCTIONAL = "개선", "기능성"
# A 수집은 인증을 'FUNC-주름' 특징('기능성 인증: 주름')으로 넘긴다. '기능성 인증: 해당 없음'은 인증이 아니다.
CERTIFIED_CLAIM = re.compile(r"기능성\s*인증\s*[:：]\s*(미백|주름|자외선)")


def functional(claims) -> bool:
    """승인 특징 중 기능성 인증 근거가 있는지. A 형식(기능성 인증: 주름) 또는 '기능성'과 '개선'이 함께 적힌 인증 문구."""
    return any(CERTIFIED_CLAIM.search(c) or (FUNCTIONAL in c and IMPROVE in c) for c in claims)


def ad_safe(claim: str, certified: bool = False) -> bool:
    """승인 특징 문장을 광고 문구 재료로 넘겨도 되는지. 수집 원문을 그대로 옮긴 특징에는 금지 표현이 있을 수 있다."""
    lowered = claim.lower()
    if any(p.lower() in lowered for p in BANNED_PHRASES):
        return False
    return IMPROVE not in claim or certified or functional([claim])

# 첫 컷이 정지 사진처럼 나오지 않게 항상 붙인다.
HOOK_MOTION = "She is already moving from the very first frame; no static pose or frozen still."
# 마지막 2초는 편집에서 실제 제품 사진(packshot:)으로 바꾼다. 영상 모델은 제품 단독 장면을 만들지 않는다.
# (2차 시험에서 end_image를 쓰자 얼굴→제품이 겹쳐 녹는 전환이 생겼다.)
END_FRAME = "No product-only shot; she holds the product until the last frame."
END_CARD_SECONDS = 2
# 제품 형태 고정: 모든 영상에 붙이고, 승인된 제품 요소(element:)가 있으면 그것과 똑같이 그리게 한다.
PRODUCT_LOCK = ("Exactly one product, identical in every shot: same shape, proportions, cap, colors and label layout; "
                "never bend, squeeze, resize, redesign, duplicate or morph it.")
ELEMENT_LOCK = "The product always matches the provided product reference element exactly."
NO_ELEMENT = "제품 요소(element:) 없음 · 장면마다 제품 모양이 달라질 수 있음"
# 엔드카드 문구(제품명 아래 행동 유도). 수집처별 고정 문구, 효능 주장 없음.
CTA = {"oliveyoung": "올리브영에서 만나보세요", "coupang": "쿠팡에서 만나보세요"}
# 내레이션 속도: Seed Audio 1.5 차분한 여성 음성 실측 약 4.5음절/초. 컷 경계를 조금 넘는 여유(1.5음절)는 허용.
SYLLABLES_PER_SECOND = 4.5
NO_PACKSHOT = "실제 제품 사진(packshot:) 없음 · 마지막 컷 라벨이 AI로 그려져 깨질 수 있음"

HANGUL = re.compile(r"[\uac00-\ud7a3]")
MIN_SCENE_SECONDS = 3  # 영상 모델 대부분의 최소 생성 길이

SYSTEM_PROMPT = """너는 한국 뷰티 쇼츠 광고 기획자다. 입력 JSON은 사람이 승인한 상품 특징과 이미지다.
규칙:
1. 승인 특징 중 대표 효능 1개와 받쳐주는 특징 1~2개만 쓴다. 특징에 없는 효능·수치·성분을 지어내지 않는다.
2. 특징은 소비자가 얻는 이득으로 바꿔 말한다. 효능은 제형·바르는 과정·마무리 장면으로 보여준다.
3. 금지: 질병 이름, 치료·재생·개선 같은 의약품 표현, 효과 보장(100%, 완벽), 1위·최고, 사용 전후 비교,
   '제가 써봤는데' 같은 경험담, 의사·전문가 연출. 미백·주름·자외선은 해당 인증 특징이 있을 때만.
4. 구성: 9:16 세로, 총 {duration}초, 컷 {scene_count}개. {layout}
5. narration·subtitle·hook·description은 한국어. video_prompt는 영어로, 화면에 보이는 것만 쓴다(효능 문구·글자 금지).
   한 컷에 주체 1개·동작 1개·카메라 움직임 1개. 동작은 작고 느리게. 라벨이 정면으로 도는 장면 금지.
   바르는 장면(이 제품): {apply_rule}. 얼굴이 보이는 거리에서, 초근접 금지.
   제품을 든 손은 가슴 높이에서 자연스럽게. 이 제품과 다른 용기·사용법(다른 제품의 튜브·펌프 등)을 연출하지 않는다.
6. shade_plan이 없으면 다른 색상 판매를 언급하거나 연출하지 않는다. 포장 배색과 수량은 색상 옵션이 아니다.
7. 전후 사진·설명도를 효능 근거로 쓰지 않는다. 실제 인물의 피부 변화나 즉각적인 효과를 연출하지 않는다.
8. 첫 컷(훅)은 첫 프레임부터 움직인다(정지 포즈 금지). 소비자 고민이나 궁금증을 화면 동작으로 보여주고,
   subtitle에 고민 질문을 짧게 쓴다(예: '요즘 피부가 푸석해 보인다면?').
9. 마지막 컷은 제품 1개만 보여준다. 라벨을 새로 그리지 않는다.
JSON만 출력한다:
{{"target": str, "hook": str, "hero_feature_id": str, "used_feature_ids": [str],
  "scenes": [{{"seconds": int, "description": str, "narration": str, "subtitle": str, "video_prompt": str}}]}}"""


SHADE_RULES = """
shade_plan이 있으면 4번 구성을 다음처럼 변경한다. 첫 컷부터 대표색만 사용하고 중반까지 발색과 마무리를 보여준다.
대표색 이름을 제품 소개 자막에 정확히 쓴다. 마지막 한 컷만 승인된 다른 색을 함께 보여준다.
이 컷의 자막은 제시된 색상명 순서대로, 내레이션은 '다른 컬러도 만나보세요.'처럼 자연스럽게 쓴다.
마지막에는 대표색 제품을 중앙에 두고 다른 색상 발색 샘플을 양옆에 배치한다. 모델의 발색과 패키지 색은 유지한다.
모든 영문 video_prompt에 {HERO}를 반드시 넣는다. 마지막 컷에서만 {ALT1}과 입력에 있는 경우 {ALT2}도 넣는다.
다른 색상명은 직접 쓰지 않는다. 마지막 컷은 색상별 독립된 발색 샘플을 나란히 보여준다.
shade_english에 토큰별 짧은 영어 색상명을 출력한다. 예: {"HERO":"coral","ALT1":"rose"}.
색상 외 효능을 새로 만들지 않는다. 모든 색상 근거 ID를 used_feature_ids에 포함한다."""


def _shades(product, verified, images):
    # 공통 스키마 유지. 승인된 색상 표기만 읽고 상품명이나 패키지에서 추론하지 않는다.
    options = {}
    primary = []
    for feature in verified:
        match = re.fullmatch(r"(대표색|대표 색상|색상|컬러|색상 옵션|컬러 옵션)\s*[:：]\s*(.+)", feature.claim.strip())
        if not match:
            continue
        names = [x.strip() for x in re.split(r"[,，/|]", match[2]) if x.strip()]
        if match[1].startswith("대표"):
            primary.extend(names)
        for name in names:
            if name not in options or match[1].startswith("대표"):
                options[name] = feature
    if len(options) < 2:
        return None, images[0]
    if len(set(primary)) > 1:
        raise ValueError("승인된 대표색이 여러 개입니다")
    hero = primary[0] if primary else (product.option_label or "").strip()
    if hero not in options:
        hero = next(iter(options))
    names = [hero] + [n for n in options if n != hero][:2]
    evidence = set(options[hero].evidence_ids)
    reference = next((im for im in images if evidence.intersection(im.evidence_ids)), images[0])
    return {"HERO": hero, **{f"ALT{i}": n for i, n in enumerate(names[1:], 1)},
            "feature_ids": list(dict.fromkeys(options[n].feature_id for n in names))}, reference


def _apply_shades(plan, shades):
    display = {k: v for k, v in shades.items() if k != "feature_ids"}
    english = plan.get("shade_english")
    if not isinstance(english, dict) or any(
            not isinstance(english.get(k), str) or
            not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9 .'-]{0,39}", english[k]) for k in display):
        return ["shade_english에 승인 색상별 영어 이름 필요"]
    if not set(shades["feature_ids"]) <= set(plan["used_feature_ids"]):
        return ["색상 근거 ID 누락"]
    scenes = plan["scenes"]
    if shades["HERO"] not in scenes[1].get("subtitle", ""):
        return ["제품 소개 자막에 대표색 이름 필요"]
    errors = []
    if any(name in plan["hook"].replace(display["HERO"], "") for key, name in display.items() if key != "HERO"):
        errors.append("훅에 다른 색상 노출")
    for i, scene in enumerate(scenes):
        reveal = i == len(scenes) - 1
        prompt = scene["video_prompt"]
        expected = set(display) if reveal else {"HERO"}
        if set(re.findall(r"\{([^{}]+)\}", prompt)) != expected:
            errors.append(f"{i+1}컷에 필요한 색상 토큰: {sorted(expected)}")
        if reveal:
            scene["subtitle"] = " · ".join(display.values())
            scene["narration"] = "다른 컬러도 만나보세요."
        else:
            copy = " ".join(scene.get(k, "") for k in ("subtitle", "narration", "description"))
            if any(name in copy.replace(display["HERO"], "") for key, name in display.items() if key != "HERO"):
                errors.append(f"{i+1}컷에 다른 색상 노출")
        for key in display:
            prompt = prompt.replace("{" + key + "}", english[key])
        if not reveal:
            for key in display:
                if key != "HERO" and re.search(r"\b" + re.escape(english[key]) + r"\b",
                                                prompt.lower().replace(english["HERO"].lower(), ""), re.I):
                    errors.append(f"{i+1}컷 영상에 다른 색상 노출")
            prompt += f" Use only the {english['HERO']} shade."
        else:
            prompt += f" Center the {english['HERO']} product with separate swatches alongside it. Keep packaging unchanged."
        scene["video_prompt"] = prompt
    return errors


def _feature_payload(product: Product, verified: list[VerifiedFeature], images: list[VerifiedImage],
                     feedback: str, previous: AdScript | None, shades=None) -> str:
    data: dict[str, Any] = {
        "product": {"name": product.name, "product_id": product.product_id, "price_krw": product.price_krw},
        "verified_features": [{"feature_id": f.feature_id, "claim": f.claim} for f in verified],
        "verified_image_count": len(images),
    }
    if shades:
        data["shade_plan"] = shades
    if feedback.strip():
        data["revision_feedback"] = feedback.strip()
    if previous is not None:
        data["previous_script"] = {"hook": previous.hook, "script": previous.script,
                                   "scenes": [s.model_dump() for s in previous.scenes]}
    return json.dumps(data, ensure_ascii=False)


def openai_llm(model: str = "gpt-6-luna", timeout: float = 60.0) -> LlmFn:
    """OpenAI Responses API를 httpx로 호출한다. 키는 환경변수에서만 읽는다."""
    def call(system: str, user: str) -> dict[str, Any]:
        key = os.environ.get("OPENAI_API_KEY", "")
        if not key:
            raise RuntimeError("OPENAI_API_KEY 미설정")
        resp = httpx.post("https://api.openai.com/v1/responses", timeout=timeout,
                          headers={"Authorization": f"Bearer {key}"},
                          # json_object 형식은 input에 'json' 단어가 있어야 한다(없으면 400, 12/28 실제 호출로 확인).
                          json={"model": model, "store": False, "instructions": system,
                                "input": f"{user}\n\n결과는 위 형식의 JSON 객체 하나로만 답한다.",
                                "text": {"format": {"type": "json_object"}}})
        resp.raise_for_status()
        body = resp.json()
        text = "".join(c.get("text", "") for item in body.get("output", []) if item.get("type") == "message"
                       for c in item.get("content", []) if c.get("type") == "output_text")
        return json.loads(text)
    return call


def spoken_length(text: str) -> float:
    """읽을 때 음절 수 추정: 한글 1, 영문 대문자 약어는 글자당 2(피디엘엘에이), 그 밖의 영문 단어 2, 숫자 1."""
    count = len(re.findall(r"[가-힣]", text))
    count += 2 * sum(len(m) for m in re.findall(r"[A-Z]{2,}", text))
    count += 2 * len(re.findall(r"\b[A-Za-z][a-z]+\b", text)) + len(re.findall(r"\d", text))
    return count


def validate_plan(plan: dict[str, Any], verified: list[VerifiedFeature], *, duration: int,
                  scene_count: int, effect_cut: bool = False) -> list[str]:
    """LLM 결과의 문제 목록을 돌려준다. 빈 목록이면 통과."""
    errors: list[str] = []
    allowed = {f.feature_id for f in verified}
    used = plan.get("used_feature_ids") or []
    if not used or not set(used) <= allowed:
        errors.append(f"승인되지 않은 특징 ID 사용: {sorted(set(used) - allowed) or '없음'}")
    if plan.get("hero_feature_id") not in set(used):
        errors.append("대표 효능 특징이 used_feature_ids에 없음")
    scenes = plan.get("scenes") or []
    if len(scenes) != scene_count:
        errors.append(f"컷 수 {len(scenes)}개 (필요 {scene_count}개)")
    seconds = [s.get("seconds") for s in scenes]
    minimum = MIN_SCENE_SECONDS
    if any(type(x) is not int or x < minimum for x in seconds):
        errors.append(f"컷 길이는 {minimum}초 이상 정수여야 함")
    elif sum(seconds) != duration:
        errors.append(f"컷 길이 합계 {sum(seconds)}초 (필요 {duration}초)")
    if not str(plan.get("hook", "")).strip():
        errors.append("훅 없음")
    for i, s in enumerate(scenes, 1):
        if type(s.get("seconds")) is int and spoken_length(str(s.get("narration", ""))) > \
                s["seconds"] * SYLLABLES_PER_SECOND + 1.5:
            errors.append(f"{i}번 컷 내레이션이 컷 길이({s['seconds']}초)보다 김")
    if scenes and not str(scenes[0].get("subtitle", "")).strip():
        errors.append("첫 컷 자막(고민 질문) 없음")
    korean = " ".join([str(plan.get("hook", ""))] +
                      [f"{s.get('narration', '')} {s.get('subtitle', '')} {s.get('description', '')}" for s in scenes])
    lowered = korean.lower()
    for phrase in BANNED_PHRASES:
        if phrase.lower() in lowered:
            errors.append(f"금지 표현: {phrase}")
    claims = " ".join(f.claim for f in verified)
    for word in CERTIFIED_ONLY:
        if word in korean and word not in claims:
            errors.append(f"인증 근거 없는 표현: {word}")
    if IMPROVE in korean and not functional([f.claim for f in verified]):
        errors.append(f"인증 근거 없는 표현: {IMPROVE}")
    for i, s in enumerate(scenes, 1):
        prompt = str(s.get("video_prompt", "")).strip()
        if not prompt:
            errors.append(f"컷 {i} 영상 프롬프트 없음")
        elif HANGUL.search(prompt):
            errors.append(f"컷 {i} 영상 프롬프트에 한글 포함 (화면에 글자가 생길 수 있음)")
        if not str(s.get("narration", "")).strip():
            errors.append(f"컷 {i} 내레이션 없음")
    return errors


# AI 영상 티를 줄이는 공통 촬영 기준(12/28 리뷰). 길면 지시가 약해져 짧게 유지한다.
# 이 문장부터 끝까지가 꼬리(촬영 기준·금지 목록). 나눠 생성할 때도 이 위치로 잘라 붙인다(video.build_parts).
NATURAL = ("Natural blinking and breathing, visible baby hairs, no heavy retouching; "
           "slow movements with gentle ease-in and ease-out; relaxed natural smile; "
           "no sudden zoom, whip pan or camera spin.")
SAME_SCENE = "Keep the same woman, outfit, background and lighting in every shot; never change location."
# 팀 고정 모델(model:teamf, assets/model)을 시작 이미지로 쓸 때만 외형을 고정한다. 다른 모델 사진에는 붙이지 않는다.
MODEL_LOCK = ("Match the start portrait's face, dark brown waves, silver hoops, heart pendant, "
              "black top, ivory cardigan and lavender background.")


def timeline_prompt(scenes: list[dict[str, Any]], avoid: str = "", continuity: str = "", lock: str = "") -> str:
    """컷별 프롬프트를 시간 순서대로 합친다. 영상 한 개로 만들 때 쓰는 전체 프롬프트.
    순서: 화면 느낌 → 고정 규칙(사람·배경·제품·손) → 컷별 → 촬영 기준·금지 목록.
    영상 모델은 앞쪽 지시를 더 잘 지키므로 망가지면 다시 만들어야 하는 규칙을 컷보다 앞에 둔다."""
    parts, t = [LOOK + ".", SAME_SCENE] + [x for x in (lock, continuity) if x], 0
    for s in scenes:
        parts.append(f"[{t}-{t + s['seconds']}s] {s['video_prompt'].strip()}")
        t += s["seconds"]
    parts.append(NATURAL + " Avoid: face morphing, extra fingers, deformed hands, warped label, "
                 "duplicate products, on-screen text, flicker, exaggerated expressions, oily or sweaty skin"
                 + ("" if continuity else ", other people's hands") + (f", {avoid}" if avoid else "") + ".")
    return " ".join(parts)


class BeautyCreative:
    """CreativeService 구현. 모델·크레딧 기본값은 회의 전 임시값이며 생성자에서 바꾼다."""

    # Kling 4.0(Higgsfield MCP)은 3~30초를 한 번에 만든다. 20초 약 50크레딧(초당 2.5, 생성 화면 확인값).
    def __init__(self, llm: LlmFn | None = None, *, duration: int = 20, scene_count: int = 5,
                 aspect_ratio: str = "9:16", provider_model: str = "kling4_0",
                 credits_per_second: float = 2.5, credit_limit: int = 50, max_attempts: int = 2,
                 allow_comparison: bool = True, audio_credits: float = 0, production: Production | None = None):
        self.llm = llm or openai_llm()
        self.duration, self.scene_count, self.aspect_ratio = duration, scene_count, aspect_ratio
        self.provider_model = provider_model
        self.credits_per_second, self.credit_limit = credits_per_second, credit_limit
        # 음성·배경음악을 같이 만들면 그 비용도 HITL 3에서 승인하는 예상 크레딧에 넣는다(AUDIO_CREDITS 참고).
        self.audio_credits = audio_credits
        # 제작 조건(내레이션·음악·자막): 비용을 예상에 넣고 조건 태그를 마지막 컷 설명에 남겨 HITL 3에서 함께 승인한다.
        self.production = production
        self.max_attempts = max_attempts
        # 승인된 비교 사진(설명도·전후 사진)은 기본으로 넣는다. 필요하면 False로 끈다.
        self.allow_comparison = allow_comparison

    def generate_script(self, product: Product, verified: list[VerifiedFeature], *,
                        verified_images: list[VerifiedImage], version: int, feedback: str = "",
                        previous: AdScript | None = None) -> AdScript:
        verified = [f for f in verified if f.product_id == product.product_id]
        # 금지·인증 필요 표현이 든 특징은 대본 재료에서 뺀다. 넘기면 LLM이 그대로 옮겨 써서 대본 검사에 계속 걸린다.
        certified = functional([f.claim for f in verified])
        held = [f.feature_id for f in verified if not ad_safe(f.claim, certified)]
        if held and len(held) == len(verified):
            raise ValueError(f"광고 문구로 쓸 수 있는 승인 특징 없음(금지·인증 필요 표현만 있음: {', '.join(held)})")
        verified = [f for f in verified if f.feature_id not in held]
        approved = [i for i in verified_images if i.product_id == product.product_id]
        images = [i for i in approved if not i.image_id.startswith(("comparison:", "packshot:", "element:"))]
        element = next((i for i in approved if i.image_id.startswith("element:")), None)
        packshot = next((i for i in approved if i.image_id.startswith("packshot:")), None)
        if not verified:
            raise ValueError("해당 상품의 승인 특징 없음")
        if not images:
            raise ValueError("해당 상품의 승인 이미지 없음")
        # 3단계: HITL 3 전에 제작 조건(모델·길이·비율)과 예상 비용을 먼저 확인한다.
        check_production(self.provider_model, self.duration, self.aspect_ratio)
        audio = self.audio_credits + (self.production.audio_credits(self.scene_count) if self.production else 0)
        estimated = math.ceil(round(self.duration * self.credits_per_second + audio, 2))
        if estimated > self.credit_limit:
            raise ValueError(f"예상 크레딧 {estimated}가 한도 {self.credit_limit} 초과")

        shades, reference = _shades(product, verified, images)
        reference = next((i for i in images if i.image_id == "model:teamf"), reference)
        effect = select_effect(verified) if not shades and (self.duration, self.scene_count) == (20, 5) else None
        count = len(DURATIONS) if effect else self.scene_count
        comparison = comparison_for(approved, effect[0]) if effect and self.allow_comparison else None
        layout = ("각 컷은 3초 이상 정수. 훅 → 모델 제품 소개 → 바르는 장면 → 바른 뒤 피부·광택 → 제품컷. "
                  "4컷이면 바르는 장면과 바른 뒤를 한 컷으로 합친다.")
        form = detect_form(product.name, [f.claim for f in verified])
        if effect:
            layout = (f"대표 효능은 {effect[1]} (hero_feature_id={effect[0]}). "
                      "고민 3초 → 제품 소개 3초 → 바르기 4초 → 모델 얼굴 클로즈업 7초 → 미소 짓는 모델과 제품 3초. "
                      f"4컷은 같은 모델을 계속 보여준다. {effect[1]}은(는) {form.spot_ko} 중심의 작은 동작과 빛으로 표현한다. "
                      "생체 변화나 제품 효과를 단정하지 않는다. "
                      "내레이션·자막에는 좌우·부위 같은 연출 지시를 쓰지 않는다('오른쪽 볼에' 금지).")
            if comparison:
                layout += " 11~17초 모델 얼굴 아래에 승인된 비교 원본을 별도 편집한다. 비교를 직접 생성하지 않는다."
        system = SYSTEM_PROMPT.format(duration=self.duration, scene_count=count, layout=layout,
                                      apply_rule=form.apply_ko)
        if shades:
            if self.scene_count < 4:
                raise ValueError("색상 소개에는 최소 4컷 필요")
            system += SHADE_RULES
        user = _feature_payload(product, verified, images, feedback, previous, shades)
        errors: list[str] = []
        for _ in range(self.max_attempts):
            prompt = user if not errors else (
                user + "\n\n이전 결과의 문제를 모두 고쳐서 다시 출력하라: " + "; ".join(errors))
            plan = self.llm(system, prompt)
            errors = validate_plan(plan, verified, duration=self.duration, scene_count=count,
                                   effect_cut=bool(effect))
            if effect and not errors:
                errors = apply_effect(plan, effect, comparison, form)
            if shades and not errors:
                errors = _apply_shades(plan, shades)
                if not errors:
                    errors = validate_plan(plan, verified, duration=self.duration, scene_count=self.scene_count)
            if not errors:
                break
        else:
            raise ValueError("LLM 대본 검증 실패: " + "; ".join(errors))

        scenes = plan["scenes"]
        scenes[0]["video_prompt"] = f"{scenes[0]['video_prompt'].strip()} {HOOK_MOTION}"
        last = scenes[-1]
        if packshot:
            last["video_prompt"] = f"{last['video_prompt'].strip()} {END_FRAME}"
            name = re.sub(r"[\[\]|]", " ", product.name).strip()
            last["description"] = (f"{last['description'].strip()} [end_card:{packshot.image_id}] "
                                   f"[end_text:{name}|{CTA[product.source]}] "
                                   f"(마지막 {END_CARD_SECONDS}초 실제 제품 사진)")
        else:
            last["description"] = f"{last['description'].strip()} ({NO_PACKSHOT})"
        if not element:
            last["description"] = f"{last['description'].strip()} ({NO_ELEMENT})"
        if held:
            last["description"] = (f"{last['description'].strip()} "
                                   f"(광고 문구에서 뺀 승인 특징: {', '.join(held)} · 금지·인증 필요 표현)")
        # 제형·부위는 상품명·특징 단어로 추정한 값이라 HITL 3에서 사람이 확인하도록 남긴다.
        last["description"] = f"{last['description'].strip()} ({form.summary})"
        if self.production:
            last["description"] = (f"{last['description'].strip()} {self.production.tag()} "
                                   f"({self.production.summary(self.duration, self.scene_count, self.credits_per_second)})")
        return AdScript(
            product_id=product.product_id, version=version,
            target=str(plan.get("target") or "20대 여성").strip(),
            hook=str(plan["hook"]).strip(),
            script=" / ".join(s["narration"].strip() for s in scenes),
            used_feature_ids=list(dict.fromkeys(plan["used_feature_ids"])),
            scenes=[Scene(seconds=s["seconds"],
                          description=f"{s['description'].strip()} | 자막: {s.get('subtitle', '').strip()}",
                          video_prompt=f"{LOOK}. {s['video_prompt'].strip()}") for s in scenes],
            video_prompt=timeline_prompt(scenes, form.avoid, form.continuity,
                                         (f"{MODEL_LOCK} " if reference.image_id == "model:teamf" else "")
                                         + PRODUCT_LOCK + (f" {ELEMENT_LOCK}" if element else "")),
            duration_seconds=self.duration, aspect_ratio=self.aspect_ratio,
            reference_image_url=reference.image_url, provider_model=self.provider_model,
            estimated_credits=estimated, credit_limit=self.credit_limit,
        )
