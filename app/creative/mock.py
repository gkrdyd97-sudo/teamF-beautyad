"""B 담당 광고 기획 Mock. 실제 구현은 creative/service.py에 추가."""
from app.shared.schemas import AdScript, Scene

class MockCreative:
    def generate_script(self, product, verified, *, verified_images, version, feedback="", previous=None):
        script=f"{product.name}. {' / '.join(f.claim for f in verified)}"
        prompt=f"Mock clean product shot, version {version}"
        return AdScript(product_id=product.product_id,version=version,target="테스트 사용자",
            hook=product.name,script=script,used_feature_ids=[f.feature_id for f in verified],
            scenes=[Scene(seconds=8,description=script,video_prompt=prompt)],video_prompt=prompt,
            duration_seconds=8,aspect_ratio="9:16",reference_image_url=verified_images[0].image_url,
            provider_model="mock",estimated_credits=2,credit_limit=2)
