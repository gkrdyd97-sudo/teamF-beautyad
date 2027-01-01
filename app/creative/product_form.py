"""받은 제품에 맞는 사용 연출: 제형(덜어내는 방식)과 바르는 부위를 상품명·승인 특징에서 읽는다.

특정 제품(튜브 크림)에 맞춘 고정 문장을 쓰지 않기 위한 모듈이다. 공통 스키마에 제품 유형 칸이 없어
상품명과 승인 특징 문구의 단어로만 판단하고, 모르면 용기를 특정하지 않는 일반 문장을 쓴다.
판단 결과는 대본 설명에 남겨 HITL 3에서 사람이 확인한다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# 바르는 부위: (부위, 찾는 단어, 영어 부위, 한국어 부위). 좌우를 정해 모든 장면에서 같은 쪽을 쓴다
# (이전 시험에서 반대쪽 볼을 만지거나 다른 사람 손이 나왔다). 제품은 왼손, 바르는 건 오른손.
AREAS = (
    ("lips", r"(?<![가-힣])립|틴트|글로스|\blip", "lips", "입술"),
    ("eyes", r"아이\s*크림|아이\s*세럼|아이\s*패치|눈가|eye", "right under-eye area", "오른쪽 눈가"),
    ("body", r"바디|핸드|body|hand", "left forearm", "왼팔"),
)
FACE = ("face", "", "right cheek", "오른쪽 볼")

# 제형: (이름, 찾는 단어, 영어 사용 동작, 한국어 규칙, 추가 금지어). 위에서부터 먼저 맞는 것을 쓴다.
# 용기를 확실히 모르는 경우(크림 등)는 '레퍼런스 이미지의 용기대로'라고만 쓰고 튜브·병을 단정하지 않는다.
FORMS = (
    ("cleanser", r"클렌징|클렌저|폼\s*클렌|cleans",
     "works a small amount into a soft lather between her palms, then gently massages it over her {spot}",
     "손바닥에서 조금 거품 내어 {spot_ko}에 부드럽게 문지른다(헹구는 장면 생략)", "water splashing"),
    ("cushion", r"쿠션|팩트|cushion",
     "presses the puff lightly into the compact, then gently pats it onto her {spot}",
     "퍼프로 가볍게 찍어 {spot_ko}에 두드린다", ""),
    ("stick", r"스틱|stick",
     "glides the stick directly and lightly across her {spot} in one smooth stroke",
     "스틱을 {spot_ko}에 직접 한 번 부드럽게 바른다", ""),
    ("lip", r"틴트|(?<![가-힣])립\s*(?:스틱|밤|오일|글로스)?|글로스",
     "applies a thin layer to the center of her lips with the applicator, then softly presses her lips together",
     "어플리케이터로 입술 가운데에 얇게 바르고 입술을 가볍게 맞댄다", "smeared lipstick outside the lip line"),
    ("mist", r"미스트|mist",
     "holds the bottle at arm's length and sprays a fine mist toward her face with her eyes closed",
     "팔 길이만큼 떨어뜨려 눈을 감고 얼굴에 가볍게 뿌린다", "dripping wet face"),
    ("pad", r"패드|pad",
     "takes one pad with her fingertips and gently wipes it outward across her {spot}",
     "패드 한 장을 손끝으로 집어 {spot_ko}을 바깥쪽으로 닦아낸다", ""),
    ("sheet", r"마스크\s*팩|시트\s*마스크|마스크시트|sheet mask",
     "smooths a sheet mask over her face with her fingertips",
     "시트 마스크를 얼굴에 펴 붙인다", ""),
    ("toner", r"토너|스킨(?!케어)|toner",
     "pours a little onto her palm, then gently pats it onto her {spot}",
     "손바닥에 조금 덜어 {spot_ko}에 가볍게 두드린다", "dripping liquid"),
    ("dropper", r"앰플|세럼|에센스|오일|ampoule|serum|essence",
     "dispenses two or three drops onto her fingertips the way the container in the reference image works, "
     "then presses them gently onto her {spot}",
     "용기 방식대로 두세 방울을 손끝에 덜어 {spot_ko}에 가볍게 눌러 바른다", "dripping liquid"),
    ("tube", r"튜브|tube",
     "squeezes a pea-sized amount from the tube onto her index fingertip, lowers the tube out of frame, "
     "then dots it on her {spot} and blends it outward with her fingertips. Never apply with the tube tip",
     "튜브에서 콩알만큼 손끝에 짜고, 튜브는 화면 밖으로 내린 뒤 손가락으로 {spot_ko}에 펴 바른다"
     "(튜브 끝으로 직접 바르기 금지)", "thick white paste"),
    ("pump", r"펌프|pump",
     "presses the pump once onto her fingertips, then spreads it gently over her {spot}",
     "펌프를 한 번 눌러 손끝에 덜고 {spot_ko}에 펴 바른다", "thick white paste"),
    ("cream", r"크림|로션|젤|밤|cream|lotion|gel|balm",
     "takes a small amount on her fingertip from the container as shown in the reference image, "
     "then dots it on her {spot} and blends it outward in a thin layer",
     "레퍼런스 이미지의 용기대로 손끝에 조금 덜어 {spot_ko}에 얇게 펴 바른다", "thick white paste"),
)
GENERIC = ("generic", "",
           "takes a small amount on her fingertips as the product in the reference image is used, "
           "then applies it to her {spot} in a thin, even layer",
           "레퍼런스 이미지의 제품 사용 방식대로 조금 덜어 {spot_ko}에 얇게 바른다", "")


@dataclass(frozen=True)
class ProductForm:
    form: str
    area: str
    spot: str       # 영어 부위
    spot_ko: str
    apply_en: str   # 바르는 동작(영어)
    apply_ko: str   # 바르는 규칙(한국어, 대본 LLM 지시용)
    avoid: str      # 이 제형에서 추가로 피할 화면

    @property
    def intro(self) -> str:
        return ("She holds the product upright in her relaxed left hand at chest height, label already facing "
                "the camera without turning it, "
                "natural grip with all five fingers, hand away from her chin and lips; no pinching or twisting.")

    @property
    def apply(self) -> str:
        if self.area == "body":
            # 제품을 든 왼손의 팔에 바르므로, 덜어낸 뒤 제품을 내려놓는다.
            return (f"Her face and left forearm stay in frame. She {self.apply_en}. She sets the product aside "
                    "out of frame before spreading. Sheer, natural finish; her right hand applies, no extreme macro.")
        return (f"Her whole face stays visible. She {self.apply_en}. "
                "Sheer, natural finish; her right hand applies, no extreme macro.")

    @property
    def continuity(self) -> str:
        """모든 장면 공통: 손·바른 쪽·제품 든 손을 고정한다."""
        return (f"The product stays in her left hand whenever she holds it; her right hand applies it, "
                f"always to her {self.spot}. Only her own two hands ever appear; no other person's hands.")

    @property
    def summary(self) -> str:
        return f"제형 판단: {self.form} · 바르는 부위: {self.spot_ko}"


def detect(name: str, claims: list[str] = ()) -> ProductForm:
    """상품명을 먼저 보고, 없으면 승인 특징 문구를 본다(특징 문구 속 다른 제품 언급에 끌려가지 않게).
    한 문구에 여러 단어가 맞으면 가장 뒤에 나온 것을 쓴다. 상품명은 보통 유형이 끝에 온다
    ('스킨 부스터 크림' → 크림, '크림 튜브' → 튜브). 끝 위치가 같으면 표의 앞 순서."""
    texts = [name, " ".join(claims)]

    def first(table, default):
        for text in texts:
            best = None
            for order, row in enumerate(table):
                if not row[1]:
                    continue
                ends = [m.end() for m in re.finditer(row[1], text, re.IGNORECASE)]
                if ends and (best is None or (max(ends), -order) > best[0]):
                    best = ((max(ends), -order), row)
            if best:
                return best[1]
        return default

    area = first(AREAS, FACE)
    form = first(FORMS, GENERIC)
    if area[0] == "lips" and form[0] not in ("lip", "stick"):
        form = next(f for f in FORMS if f[0] == "lip")
    fmt = {"spot": area[2], "spot_ko": area[3]}
    return ProductForm(form=form[0], area=area[0], spot=area[2], spot_ko=area[3],
                       apply_en=form[2].format(**fmt), apply_ko=form[3].format(**fmt), avoid=form[4])
