"""B 담당 작업 파일. Schema와 계약을 유지하세요."""
class BeautyCreative:
    def generate_script(self, product, verified, *, verified_images, version, feedback="", previous=None):
        raise NotImplementedError("B: 승인된 특징·이미지 기반 대본/프롬프트 생성")
