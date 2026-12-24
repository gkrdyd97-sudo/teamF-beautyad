"""A 담당 공통 Mock. 실제 수집 서비스는 collection/service.py에 구현."""
from datetime import datetime, timezone
from app.shared.schemas import Product, Candidate, ProductDetail, Evidence, ProductImage, ExtractedFeature

class MockCollection:
    def collect_products(self, source, source_url, limit):
        now=datetime.now(timezone.utc)
        return [Product(source=source,product_id=f"MOCK-P{i:03}",rank=i,name=name,
           price_krw=price,product_url=f"https://example.com/{source}/p{i}",
           source_url=source_url,collected_at=now)
            for i,name,price in [(1,"테스트 수분크림",17000),(2,"테스트 선크림",22000)][:limit]]

    def analyze_product(self, product, *, feedback=""):
        now=datetime.now(timezone.utc)
        claim="용량 50mL"
        evidence=Evidence(evidence_id="E001",source_url=product.product_url,source_type="text",
                          excerpt=claim,locator="Mock 상세 정보",captured_at=now)
        image_evidence=Evidence(evidence_id="E002",source_url=product.product_url,source_type="image",
                         excerpt="가상의 테스트 이미지",locator="Mock 상품 이미지",captured_at=now)
        image=ProductImage(image_id="IMG001",product_id=product.product_id,
                    image_url=f"https://example.com/mock/{product.product_id}.jpg",evidence_ids=["E002"])
        return Candidate(detail=ProductDetail(product=product,evidence=[evidence,image_evidence],images=[image]),
              features=[ExtractedFeature(feature_id="F001",product_id=product.product_id,claim=claim,evidence_ids=["E001"])],
              ad_fit_score=80,reason="가상 상품 데이터")
