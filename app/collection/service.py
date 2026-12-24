"""A 담당 작업 파일. 아래 계약을 실제 데이터 소스로 구현하세요."""
from app.shared.interfaces import CollectionService
class BeautyCollection:
    def collect_products(self, source, source_url, limit):
        raise NotImplementedError("A: 허용된 뷰티 랭킹 데이터 수집 구현")
    def analyze_product(self, product, *, feedback=""):
        raise NotImplementedError("A: 선택 상품 근거·특징·이미지 분석 구현")
