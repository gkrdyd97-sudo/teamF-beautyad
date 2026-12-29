"""B: BeautyCreative 단위 테스트. 외부 LLM 호출 없이 가짜 함수로 검증한다."""
import copy
import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

from app.creative.service import BeautyCreative, validate_plan
from app.shared.contracts import validate_script_features, validate_script_images
from app.shared.schemas import Product, VerifiedFeature, VerifiedImage

NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)
PRODUCT = Product(source="oliveyoung", product_id="TINT-1", rank=1, name="워터 글로우 틴트",
                  product_url="https://example.com/p/tint-1", source_url="https://example.com/rank",
                  collected_at=NOW)
APPROVED = dict(approval_id="ap-1", approved_by="reviewer", approved_at=NOW)
FEATURES = [VerifiedFeature(feature_id=f, product_id="TINT-1", claim=c, evidence_ids=["E1"], **APPROVED)
            for f, c in [("F1", "물처럼 가벼운 워터 제형"), ("F2", "입술에 맑게 물드는 발색"), ("F3", "촉촉한 광택 마무리")]]
IMAGES = [VerifiedImage(image_id="IMG1", product_id="TINT-1", image_url="https://example.com/tint.jpg",
                        evidence_ids=["E2"], **APPROVED)]

PLAN = {
    "target": "20대 여성, 데일리 메이크업",
    "hook": "물처럼 가벼운 틴트, 본 적 있어요?",
    "hero_feature_id": "F2",
    "used_feature_ids": ["F2", "F1", "F3"],
    "scenes": [
        {"seconds": 3, "description": "제형 훅", "narration": "물처럼 가벼운 틴트, 본 적 있어요?",
         "subtitle": "물처럼 가볍게", "video_prompt": "Extreme macro close-up of a clear coral drop falling from the applicator tip."},
        {"seconds": 5, "description": "모델 소개", "narration": "입술에 맑게 물드는 코랄 컬러",
         "subtitle": "맑게 물드는 발색", "video_prompt": "Medium close-up, the woman holds the tint near her lips and smiles softly."},
        {"seconds": 5, "description": "바르는 장면", "narration": "가운데 톡, 손끝으로 펴면 그라데이션",
         "subtitle": "톡, 펴 바르기", "video_prompt": "Close-up of the lips, one tap of the applicator, then a fingertip pats the color outward."},
        {"seconds": 4, "description": "광택 마무리", "narration": "촉촉한 광택까지 그대로",
         "subtitle": "촉촉한 광택 마무리", "video_prompt": "Three-quarter profile, soft light glides across glossy coral lips."},
        {"seconds": 3, "description": "제품컷", "narration": "워터 글로우 틴트",
         "subtitle": "워터 글로우 틴트", "video_prompt": "The tint bottle on a shallow water surface, slow orbit, label unchanged."},
    ],
}


class FakeLlm:
    def __init__(self, *plans):
        self.plans, self.calls = list(plans), []

    def __call__(self, system, user):
        self.calls.append((system, user))
        return copy.deepcopy(self.plans.pop(0))


class CreativeServiceTest(unittest.TestCase):
    def test_effect_timeline_and_disclosure(self):
        # 테스트 제품은 립 틴트: 바르기·효능 장면이 입술 기준이어야 한다(튜브 크림 연출이 붙으면 안 된다).
        for effect, motif in [("탄력", "firm-looking contour"), ("보습", "presses her lips together"),
                              ("진정", "relaxes her expression"), ("광채", "glossy finish on her lips")]:
            with self.subTest(effect=effect):
                feature = FEATURES[1].model_copy(update={"claim": "대표 효능: " + effect})
                plan = copy.deepcopy(PLAN)
                for scene, seconds in zip(plan["scenes"], [3, 3, 4, 7, 3]):
                    scene["seconds"] = seconds
                svc, llm = self.make(plan)
                script = svc.generate_script(PRODUCT, [FEATURES[0], feature, FEATURES[2]],
                                             verified_images=IMAGES, version=1)
                self.assertIn("5개", llm.calls[0][0])
                self.assertIn("[10-17s] One continuous close-up", script.video_prompt)
                self.assertIn("center of her lips with the applicator", script.scenes[2].video_prompt)
                self.assertNotIn("tube", script.video_prompt)
                self.assertIn("lips", script.scenes[0].video_prompt)
                self.assertIn("제형 판단: lip · 바르는 부위: 입술", script.scenes[-1].description)
                self.assertIn("relaxed left hand at chest height", script.scenes[1].video_prompt)
                self.assertIn("holding the product in her left hand beside her face", script.scenes[4].video_prompt)
                self.assertIn("Only her own two hands ever appear", script.video_prompt)
                self.assertIn("Natural blinking", script.video_prompt)
                self.assertIn("same background as the first frame", script.scenes[3].video_prompt)
                self.assertIn("never change location", script.video_prompt)
                self.assertNotIn("window", script.video_prompt)
                self.assertTrue(all(s.seconds >= 3 for s in script.scenes))
                self.assertIn(motif, script.scenes[3].video_prompt)
                self.assertNotIn("이해를 돕기 위한 연출 이미지", script.scenes[3].description)
                self.assertIn("[17-20s]", script.video_prompt)
                self.assertIn("oily or sweaty skin", script.video_prompt)
                self.assertEqual(sum(s.seconds for s in script.scenes), 20)

    def test_any_product_gets_its_own_use_and_effect(self):
        cases = [  # (상품명, 효능, 바르기 장면에 있어야 할 말, 효능 장면에 있어야 할 말, 없어야 할 말)
            ("쥬베시스 볼륨샷 리프팅 크림 튜브 30ml", "탄력", "Never apply with the tube tip", "cheek contour", "dropper"),
            ("비타 브라이트닝 세럼 50ml", "톤업", "two or three drops", "bright-looking tone", "tube"),
            ("시카 카밍 토너 200ml", "진정", "pours a little onto her palm", "relaxes her expression", "tube"),
            ("데일리 선스틱 SPF50+", "자외선 차단", "glides the stick", "bright side light", "tube"),
            ("커버 쿠션 21호", "광채", "presses the puff", "cheekbone", "tube"),
            ("수분 아이크림", "보습", "under-eye area", "under-eye area", "tube"),
            ("모이스처 크림", "보습", "from the container as shown in the reference image", "dewy", "tube"),
            ("포어 클리어 앰플", "모공", "two or three drops", "skin texture", "tube"),
            # 바디: 제품을 든 왼손의 팔에 바르므로 내려놓고, 효능 장면에 팔이 보여야 한다.
            ("릴렉싱 바디로션 펌프", "보습", "sets the product aside", "left forearm both in frame", "tube"),
        ]
        for name, effect, apply_text, motif_text, absent in cases:
            with self.subTest(product=name):
                product = PRODUCT.model_copy(update={"name": name})
                feature = FEATURES[1].model_copy(update={"claim": "대표 효능: " + effect})
                plan = copy.deepcopy(PLAN)
                for scene, seconds in zip(plan["scenes"], [3, 3, 4, 7, 3]):
                    scene["seconds"] = seconds
                svc, llm = self.make(plan)
                script = svc.generate_script(product, [FEATURES[0], feature, FEATURES[2]],
                                             verified_images=IMAGES, version=1)
                self.assertIn(apply_text, script.scenes[2].video_prompt)
                self.assertIn(motif_text, script.scenes[3].video_prompt)
                self.assertNotIn(absent, " ".join(s.video_prompt for s in script.scenes[1:]))
                self.assertIn("concerned look", script.scenes[0].video_prompt)
                self.assertIn("relaxed left hand at chest height", script.scenes[1].video_prompt)
                self.assertNotIn("튜브", llm.calls[0][0].split("바르는 장면(이 제품):")[1].split("\n")[0]
                                 if "튜브" not in name else "")

    def test_unknown_product_type_stays_generic(self):
        from app.creative.product_form import detect
        form = detect("신상 멀티 제품")
        self.assertEqual((form.form, form.area), ("generic", "face"))
        self.assertNotIn("tube", form.apply)
        # 특징 문구보다 상품명을 먼저 본다.
        self.assertEqual(detect("수분 크림", ["세럼보다 가벼운 제형"]).form, "cream")
        for name, form, area in [("스킨 부스터 크림", "cream", "face"), ("리프팅 크림 튜브", "tube", "face"),
                                 ("슬립 마스크 크림", "cream", "face"), ("워터 립 오일", "lip", "lips"),
                                 ("약산성 클렌징 폼", "cleanser", "face"), ("바디 로션", "cream", "body"),
                                 ("레드 틴트", "lip", "lips"), ("아이크림", "cream", "eyes")]:
            got = detect(name)
            self.assertEqual((got.form, got.area), (form, area), name)

    def test_comparison_only_for_matching_effect_and_ad_permission(self):
        feature = FEATURES[1].model_copy(update={"claim": "피부 탄력 케어"})
        plan = copy.deepcopy(PLAN)
        for scene, seconds in zip(plan["scenes"], [3, 3, 4, 7, 3]):
            scene["seconds"] = seconds
        for role, included in [("ad:diagram:F2", True), ("ad:photo:F2", True),
                               ("ad:diagram:F1", False), ("internal:diagram:F2", False)]:
            image_id = "comparison:" + role + ":" + "a"*64
            extra = IMAGES[0].model_copy(update={"image_id": image_id, "image_url": PRODUCT.product_url})
            svc, _ = self.make(plan)
            script = svc.generate_script(PRODUCT, [FEATURES[0], feature, FEATURES[2]],
                                         verified_images=[extra, *IMAGES], version=1)
            self.assertEqual(script.reference_image_url, IMAGES[0].image_url)
            self.assertEqual(image_id in script.scenes[3].description, included)
            # 기본은 포함. allow_comparison=False면 비교 사진을 넣지 않는다.
            svc, _ = self.make(plan, allow_comparison=False)
            script = svc.generate_script(PRODUCT, [FEATURES[0], feature, FEATURES[2]],
                                         verified_images=[extra, *IMAGES], version=1)
            self.assertNotIn("comparison:", script.scenes[3].description)
            self.assertNotIn(image_id, script.video_prompt)

    def test_effect_requires_matching_approval_and_timing(self):
        feature = FEATURES[1].model_copy(update={"claim": "피부 탄력 케어"})
        plan = copy.deepcopy(PLAN)
        # 5컷·합계 20초지만 효능 컷 순서(3,3,4,6,4)가 아님
        svc, _ = self.make(plan, max_attempts=1)
        with self.assertRaisesRegex(ValueError, "시각화 컷 길이"):
            svc.generate_script(PRODUCT, FEATURES[:1]+[feature]+FEATURES[2:], verified_images=IMAGES, version=1)
        plan["hero_feature_id"] = "F1"
        svc, _ = self.make(plan, max_attempts=1)
        with self.assertRaisesRegex(ValueError, "대표 효능 ID 불일치"):
            svc.generate_script(PRODUCT, FEATURES[:1]+[feature]+FEATURES[2:], verified_images=IMAGES, version=1)

    def test_comparison_caption_is_not_an_effect(self):
        feature = FEATURES[1].model_copy(update={"claim": "탄력 비교 설명도 (제품 효능과 무관)"})
        svc, _ = self.make(PLAN)
        script = svc.generate_script(PRODUCT, FEATURES[:1]+[feature]+FEATURES[2:], verified_images=IMAGES, version=1)
        self.assertEqual(len(script.scenes), 5)

    def shade_plan(self):
        plan = copy.deepcopy(PLAN)
        plan.update(shade_english={"HERO": "coral", "ALT1": "rose", "ALT2": "berry"})
        plan["used_feature_ids"].append("colors")
        plan["scenes"][1]["subtitle"] = "01 코랄"
        for scene in plan["scenes"]:
            scene["video_prompt"] = scene["video_prompt"].replace("coral", "warm") + " {HERO}"
        plan["scenes"][-1]["video_prompt"] = "Show {HERO} with {ALT1} and {ALT2} swatches."
        return plan

    def test_shades_only_in_last_shot(self):
        product = PRODUCT.model_copy(update={"option_label": "01 코랄"})
        colors = FEATURES[0].model_copy(update={"feature_id": "colors", "claim": "색상 옵션: 02 로즈, 01 코랄, 03 베리"})
        svc, llm = self.make(self.shade_plan())
        effect = FEATURES[1].model_copy(update={"claim": "보습"})
        script = svc.generate_script(product, [FEATURES[0], effect, FEATURES[2], colors], verified_images=IMAGES, version=1)
        self.assertEqual(len(script.scenes), 5)
        self.assertEqual(json.loads(llm.calls[0][1])["shade_plan"]["HERO"], "01 코랄")
        for shot in script.scenes[:-1]:
            self.assertIn("coral", shot.video_prompt)
            self.assertNotRegex(shot.video_prompt, "rose|berry")
        self.assertIn("01 코랄 · 02 로즈 · 03 베리", script.scenes[-1].description)
        self.assertIn("coral with rose and berry", script.video_prompt)
        self.assertTrue(script.script.endswith("다른 컬러도 만나보세요."))

    def test_early_shade_rejected(self):
        colors = FEATURES[0].model_copy(update={"feature_id": "colors", "claim": "색상: 01 코랄/02 로즈/03 베리"})
        bad = self.shade_plan()
        bad["scenes"][3]["video_prompt"] += " {ALT1}"
        svc, _ = self.make(bad, max_attempts=1)
        with self.assertRaisesRegex(ValueError, "4컷"):
            svc.generate_script(PRODUCT, FEATURES + [colors], verified_images=IMAGES, version=1)

    def test_no_variants_for_packaging_or_one_shade(self):
        for claim in ["패키지: 네이비, 실버", "수량: 1개, 2개", "색상: 코랄"]:
            svc, llm = self.make(PLAN)
            svc.generate_script(PRODUCT, FEATURES + [FEATURES[0].model_copy(update={"claim": claim})],
                                verified_images=IMAGES, version=1)
            self.assertNotIn("shade_plan", json.loads(llm.calls[0][1]))

    def make(self, *plans, **kw):
        llm = FakeLlm(*plans)
        opts = {"duration": 20, "scene_count": 5, "credit_limit": 60, **kw}
        return BeautyCreative(llm, **opts), llm

    def test_structural_and_procedure_claims_rejected(self):
        for phrase in ["무너진 피부 구조", "PDLLA로 꽉 찬 콜라겐 채움", "꺼진 볼륨감", "시술 없이 리프팅 효과"]:
            plan = copy.deepcopy(PLAN)
            plan["scenes"][3]["subtitle"] = phrase
            self.assertTrue(any("금지 표현" in e for e in validate_plan(plan, FEATURES, duration=20, scene_count=5)),
                            phrase)

    def test_hook_moves_and_shows_concern_subtitle(self):
        plan = copy.deepcopy(PLAN)
        plan["scenes"][0]["subtitle"] = " "
        self.assertIn("첫 컷 자막(고민 질문) 없음", validate_plan(plan, FEATURES, duration=20, scene_count=5))
        svc, llm = self.make(PLAN)
        script = svc.generate_script(PRODUCT, FEATURES, verified_images=IMAGES, version=1)
        self.assertIn("no static pose", script.scenes[0].video_prompt)
        self.assertIn("[0-3s]", script.video_prompt)
        self.assertIn("정지 포즈 금지", llm.calls[0][0])

    def test_fixed_model_precedes_product(self):
        model = IMAGES[0].model_copy(update={"image_id": "model:teamf",
                                             "image_url": "https://example.com/model.png"})
        svc, _ = self.make(PLAN)
        script = svc.generate_script(PRODUCT, FEATURES, verified_images=[*IMAGES, model], version=1)
        self.assertEqual(str(script.reference_image_url), str(model.image_url))
        self.assertIn("heart pendant", script.video_prompt)
        self.assertLess(script.video_prompt.index("heart pendant"), script.video_prompt.index("[0-"))
        svc, _ = self.make(PLAN)  # 다른 모델 사진이면 팀 모델 외형을 강요하지 않는다
        self.assertNotIn("heart pendant", svc.generate_script(PRODUCT, FEATURES, verified_images=IMAGES,
                                                              version=1).video_prompt)

    def test_packshot_becomes_end_frame_not_start_frame(self):
        pack = IMAGES[0].model_copy(update={"image_id": "packshot:front",
                                            "image_url": "https://example.com/pack.jpg"})
        svc, _ = self.make(PLAN)
        script = svc.generate_script(PRODUCT, FEATURES, verified_images=[pack, *IMAGES], version=1)
        self.assertEqual(script.reference_image_url, IMAGES[0].image_url)
        self.assertIn("[end_card:packshot:front]", script.scenes[-1].description)
        self.assertIn("No product-only shot", script.scenes[-1].video_prompt)
        self.assertIn("duplicate products", script.video_prompt)
        svc, _ = self.make(PLAN)
        script = svc.generate_script(PRODUCT, FEATURES, verified_images=IMAGES, version=1)
        self.assertIn("실제 제품 사진(packshot:) 없음", script.scenes[-1].description)

    def test_prompt_puts_locks_first_without_repeats(self):
        # 망가지면 재생성해야 하는 규칙(사람·배경·제품·손)은 컷보다 앞에, 같은 지시는 한 번만.
        element = IMAGES[0].model_copy(update={"image_id": "element:f37c5c8f-11d4-4f1b-9fed-8ffe10a93602"})
        packshot = IMAGES[0].model_copy(update={"image_id": "packshot:p1"})
        for name in ("워터 글로우 틴트", "수분 크림 튜브", "바디로션 펌프"):
            with self.subTest(product=name):
                plan = copy.deepcopy(PLAN)
                for scene, seconds in zip(plan["scenes"], [3, 3, 4, 7, 3]):
                    scene["seconds"] = seconds
                svc, _ = self.make(plan)
                product = PRODUCT.model_copy(update={"name": name})
                feature = FEATURES[1].model_copy(update={"claim": "대표 효능: 보습"})
                prompt = svc.generate_script(product, [FEATURES[0], feature, FEATURES[2]],
                                             verified_images=[*IMAGES, element, packshot], version=1).video_prompt
                first_cut = prompt.index("[0-")
                for rule in ("Keep the same woman", "identical in every shot", "reference element",
                             "Only her own two hands"):
                    self.assertLess(prompt.index(rule), first_cut, rule)
                self.assertLess(first_cut, prompt.index("Avoid:"))
                for phrase in ("Exactly one product", "eyes open", "whole face", "other people's hands",
                               "until the last frame"):
                    self.assertLessEqual(prompt.count(phrase), 1, phrase)
                self.assertNotRegex(prompt, r"lips (feels|looks|stays)|tube tip,")
                # 효능 구성은 컷 동작을 코드가 정한다: LLM 화면 문장(초근접·물 위 제품 등)은 쓰지 않고 카메라는 컷당 1개.
                self.assertNotIn("Extreme macro", prompt)
                self.assertNotIn("water surface", prompt)
                self.assertEqual(prompt.count("Static camera."), 3)

    def test_product_shape_locked_and_element_never_start_frame(self):
        element = IMAGES[0].model_copy(update={"image_id": "element:f37c5c8f-11d4-4f1b-9fed-8ffe10a93602",
                                               "image_url": "https://example.com/pack.jpg"})
        svc, _ = self.make(PLAN)
        script = svc.generate_script(PRODUCT, FEATURES, verified_images=[element, *IMAGES], version=1)
        self.assertEqual(script.reference_image_url, IMAGES[0].image_url)
        self.assertIn("identical in every shot", script.video_prompt)
        self.assertIn("product reference element", script.video_prompt)
        svc, _ = self.make(PLAN)
        script = svc.generate_script(PRODUCT, FEATURES, verified_images=IMAGES, version=1)
        self.assertIn("identical in every shot", script.video_prompt)
        self.assertNotIn("reference element", script.video_prompt)

    def test_openai_request_mentions_json_in_input(self):
        from unittest.mock import patch
        import httpx
        from app.creative.service import openai_llm
        sent = {}
        def post(url, **kw):
            sent.update(kw["json"])
            return httpx.Response(200, request=httpx.Request("POST", url), json={"output": [
                {"type": "message", "content": [{"type": "output_text", "text": "{\"ok\": 1}"}]}]})
        with patch.dict("os.environ", {"OPENAI_API_KEY": "test"}), patch("httpx.post", side_effect=post):
            self.assertEqual(openai_llm()("system", "대본을 써라"), {"ok": 1})
        self.assertEqual(sent["model"], "gpt-6-luna")
        self.assertIn("json", sent["input"].lower())

    def test_narration_must_fit_scene_length(self):
        from app.creative.service import spoken_length
        self.assertEqual(spoken_length("쥬베시스 PDLLA 크림"), 6 + 10)
        bad = copy.deepcopy(PLAN)
        bad["scenes"][0]["narration"] = "물처럼 가볍고 촉촉한 틴트를 아직 한 번도 본 적이 없다면 지금 보세요"
        svc, _ = self.make(bad, bad)
        with self.assertRaisesRegex(ValueError, "1번 컷 내레이션이 컷 길이"):
            svc.generate_script(PRODUCT, FEATURES, verified_images=IMAGES, version=1)

    def test_end_text_and_review_warnings(self):
        pack = IMAGES[0].model_copy(update={"image_id": "packshot:front", "image_url": "https://example.com/p.jpg"})
        svc, _ = self.make(PLAN)
        script = svc.generate_script(PRODUCT, FEATURES, verified_images=[pack, *IMAGES], version=1)
        self.assertIn(f"[end_text:{PRODUCT.name}|올리브영에서 만나보세요]", script.scenes[-1].description)
        self.assertIn("제품 요소(element:) 없음", script.scenes[-1].description)

    def test_valid_plan_becomes_contract_script(self):
        svc, llm = self.make(PLAN)
        script = svc.generate_script(PRODUCT, FEATURES, verified_images=IMAGES, version=1)
        self.assertEqual((script.product_id, script.version, script.duration_seconds), ("TINT-1", 1, 20))
        self.assertEqual(sum(s.seconds for s in script.scenes), 20)
        self.assertEqual(str(script.reference_image_url), "https://example.com/tint.jpg")
        self.assertIn("[0-3s]", script.video_prompt)
        self.assertIn("[17-20s]", script.video_prompt)
        self.assertLessEqual(script.estimated_credits, script.credit_limit)
        validate_script_features(script, FEATURES)
        validate_script_images(script, IMAGES)
        self.assertEqual(len(llm.calls), 1)

    def test_audio_cost_is_part_of_approved_estimate(self):
        from app.creative.service import AUDIO_CREDITS, BeautyCreative
        svc = BeautyCreative(llm=lambda *_: PLAN, audio_credits=AUDIO_CREDITS, credit_limit=50 + AUDIO_CREDITS)
        script = svc.generate_script(PRODUCT, FEATURES, verified_images=IMAGES, version=1)
        self.assertEqual((script.estimated_credits, script.credit_limit), (50 + AUDIO_CREDITS, 50 + AUDIO_CREDITS))
        with self.assertRaisesRegex(ValueError, "한도"):
            BeautyCreative(llm=lambda *_: PLAN, audio_credits=AUDIO_CREDITS).generate_script(
                PRODUCT, FEATURES, verified_images=IMAGES, version=1)

    def test_production_terms_and_cost_breakdown_are_in_approved_script(self):
        from app.creative.service import BeautyCreative
        from app.shared.contracts import content_hash
        from app.video.production import Production, approved_tag
        prod = Production("c25f78a0-714e-42af-8da3-a399cef94968", "seed_audio_1_5", False, True)
        script = BeautyCreative(llm=lambda *_: PLAN, production=prod, credit_limit=52).generate_script(
            PRODUCT, FEATURES, verified_images=IMAGES, version=1)
        self.assertEqual((script.estimated_credits, script.credit_limit), (52, 52))
        last = script.scenes[-1].description
        self.assertEqual(approved_tag(last), prod.tag())
        for text in ("내레이션 Hana · Seed Audio 1.5", "배경음악 없음", "자막 있음", "영상 50", "내레이션 1.6", "= 51.6 → 52"):
            self.assertIn(text, last)
        self.assertNotIn("production", last.rsplit("| 자막:", 1)[1])   # 화면 자막에는 나오지 않음
        other = BeautyCreative(llm=lambda *_: PLAN, production=Production(None, "seed_audio_1_5", False, True),
                               credit_limit=52).generate_script(PRODUCT, FEATURES, verified_images=IMAGES, version=1)
        self.assertNotEqual(content_hash(script), content_hash(other))   # 조건이 바뀌면 승인 대상 hash도 바뀜

    def test_input_sends_only_approved_claims(self):
        svc, llm = self.make(PLAN)
        svc.generate_script(PRODUCT, FEATURES, verified_images=IMAGES, version=1, feedback="더 밝게")
        payload = json.loads(llm.calls[0][1])
        self.assertEqual([f["feature_id"] for f in payload["verified_features"]], ["F1", "F2", "F3"])
        self.assertEqual(payload["revision_feedback"], "더 밝게")

    def test_unsafe_feature_is_held_from_script_input(self):
        risky = FEATURES + [VerifiedFeature(feature_id="F9", product_id="TINT-1", claim="입술 각질 치료 효과",
                                            evidence_ids=["E1"], **APPROVED)]
        svc, llm = self.make(PLAN)
        script = svc.generate_script(PRODUCT, risky, verified_images=IMAGES, version=1)
        payload = json.loads(llm.calls[0][1])
        self.assertNotIn("F9", [f["feature_id"] for f in payload["verified_features"]])
        self.assertIn("광고 문구에서 뺀 승인 특징: F9", script.scenes[-1].description)

    def test_only_unsafe_features_stop_before_llm(self):
        risky = [VerifiedFeature(feature_id="F9", product_id="TINT-1", claim="피부 재생 100%",
                                 evidence_ids=["E1"], **APPROVED)]
        svc, llm = self.make(PLAN)
        with self.assertRaisesRegex(ValueError, "광고 문구로 쓸 수 있는 승인 특징 없음"):
            svc.generate_script(PRODUCT, risky, verified_images=IMAGES, version=1)
        self.assertEqual(llm.calls, [])

    def test_improve_needs_functional_certification(self):
        from app.creative.service import ad_safe, validate_plan
        self.assertFalse(ad_safe("주름 개선"))
        self.assertTrue(ad_safe("식약처 기능성 주름 개선 인증"))
        plan = copy.deepcopy(PLAN)
        plan["scenes"][1]["narration"] = "주름 개선 기능성 크림"
        certified = [VerifiedFeature(feature_id="F1", product_id="TINT-1", claim="식약처 기능성 주름 개선 인증",
                                     evidence_ids=["E1"], **APPROVED)]
        errors = validate_plan(plan, certified, duration=20, scene_count=len(plan["scenes"]))
        self.assertFalse([e for e in errors if "인증 근거" in e])
        errors = validate_plan(plan, FEATURES, duration=20, scene_count=len(plan["scenes"]))
        self.assertIn("인증 근거 없는 표현: 개선", errors)

    def test_collection_functional_feature_allows_improve(self):
        """A 수집 형식: 인증은 FUNC-주름('기능성 인증: 주름'), 효능은 별도 특징('주름 개선')."""
        from app.creative.service import ad_safe, functional, validate_plan
        claims = ["대표 효능: 주름", "주름 개선", "기능성 인증: 주름"]
        self.assertTrue(functional(claims))
        self.assertFalse(functional(["기능성 인증: 해당 없음", "주름 개선"]))
        self.assertTrue(ad_safe("주름 개선", certified=True))
        self.assertFalse(ad_safe("주름 개선"))
        feats = [VerifiedFeature(feature_id=f"F{i}", product_id="TINT-1", claim=c, evidence_ids=["E1"], **APPROVED)
                 for i, c in enumerate(claims, 1)]
        plan = copy.deepcopy(PLAN)
        plan["scenes"][1]["narration"] = "주름 개선 기능성 크림"
        errors = validate_plan(plan, feats, duration=20, scene_count=len(plan["scenes"]))
        self.assertFalse([e for e in errors if "인증 근거" in e])

    def test_retries_once_with_errors_then_succeeds(self):
        bad = copy.deepcopy(PLAN)
        bad["scenes"][1]["narration"] = "입술 각질 개선, 제가 써봤는데 최고예요"
        svc, llm = self.make(bad, PLAN)
        svc.generate_script(PRODUCT, FEATURES, verified_images=IMAGES, version=2)
        self.assertEqual(len(llm.calls), 2)
        self.assertIn("금지 표현", llm.calls[1][1])

    def test_raises_after_max_attempts(self):
        bad = copy.deepcopy(PLAN)
        bad["used_feature_ids"] = ["F2", "F999"]
        svc, _ = self.make(bad, bad)
        with self.assertRaisesRegex(ValueError, "승인되지 않은 특징"):
            svc.generate_script(PRODUCT, FEATURES, verified_images=IMAGES, version=1)

    def test_validation_rules(self):
        def errs(mutate):
            plan = copy.deepcopy(PLAN)
            mutate(plan)
            return " ".join(validate_plan(plan, FEATURES, duration=20, scene_count=5))
        self.assertEqual(errs(lambda p: None), "")
        self.assertIn("합계", errs(lambda p: p["scenes"][0].update(seconds=4)))
        self.assertIn("3초 이상", errs(lambda p: p["scenes"][0].update(seconds=2)))
        self.assertIn("한글", errs(lambda p: p["scenes"][0].update(video_prompt="보습 효과 클로즈업")))
        self.assertIn("인증 근거", errs(lambda p: p["scenes"][1].update(subtitle="미백 틴트")))
        self.assertIn("컷 수", errs(lambda p: p["scenes"].pop()))
        self.assertIn("대표 효능", errs(lambda p: p.update(hero_feature_id="F9")))

    def test_rejects_missing_inputs_and_credit_over_limit(self):
        svc, llm = self.make(PLAN)
        with self.assertRaisesRegex(ValueError, "승인 이미지"):
            svc.generate_script(PRODUCT, FEATURES, verified_images=[], version=1)
        svc, llm = self.make(PLAN, credit_limit=10)
        with self.assertRaisesRegex(ValueError, "한도"):
            svc.generate_script(PRODUCT, FEATURES, verified_images=IMAGES, version=1)
        self.assertEqual(llm.calls, [])

    def test_defaults_match_kling4_single_request(self):
        svc = BeautyCreative(FakeLlm())
        self.assertEqual((svc.duration, svc.scene_count, svc.provider_model), (20, 5, "kling4_0"))
        self.assertEqual((svc.credits_per_second, svc.credit_limit), (2.5, 50))

    def test_production_conditions_checked_before_llm(self):
        for kw in ({"provider_model": "seedance_2_0"}, {"duration": 31, "scene_count": 5},
                   {"aspect_ratio": "4:5"}):
            svc, llm = self.make(PLAN, **kw)
            with self.assertRaises(ValueError):
                svc.generate_script(PRODUCT, FEATURES, verified_images=IMAGES, version=1)
            self.assertEqual(llm.calls, [])

    def test_mock_fixture_bundle_works(self):
        bundle = json.loads(Path("mocks/verified_bundle.json").read_text(encoding="utf-8"))
        product = Product.model_validate(bundle["selected_product"])
        feats = [VerifiedFeature.model_validate(f) for f in bundle["verified_features"]]
        imgs = [VerifiedImage.model_validate(i) for i in bundle["verified_images"]]
        plan = copy.deepcopy(PLAN)
        plan.update(hero_feature_id="F001", used_feature_ids=["F001"])
        svc, _ = self.make(plan)
        script = svc.generate_script(product, feats, verified_images=imgs, version=1)
        self.assertEqual(script.used_feature_ids, ["F001"])


if __name__ == "__main__":
    unittest.main()
