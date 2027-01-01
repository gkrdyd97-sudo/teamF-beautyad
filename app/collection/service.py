"""A 담당: 올리브영 랭킹 목록과, HITL 1에서 고른 상품의 근거·특징·이미지 분석.

이 코드는 올리브영에 접속하지 않는다. 랭킹 페이지는 robots.txt가 허용한 Claude가 브라우저로 저장한다.
- 목록: 저장한 페이지에서 만든 ranking.csv(clipboard.py)
- 상세: 사람이 작성한 상품 정보 시트(docs/shorts-template.pdf 항목, worksheet.py)
DB 변경·승인은 하지 않는다. 실패는 예외로 알리고, 예전 데이터나 빈 목록으로 숨기지 않는다.
"""
from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.collection.analysis import build_candidate, extract
from app.collection.ranking import CollectionError, is_ranking, read_ranking
from app.collection.worksheet import load, root_dir
from app.shared.schemas import Candidate, Product

LlmFn = Callable[[str, str], dict[str, Any]]


class BeautyCollection:
    """CollectionService 구현. llm은 테스트에서 가짜로 바꿀 수 있다."""

    def __init__(self, *, root: str | Path | None = None, llm: LlmFn | None = None, comparison_dir: str | Path | None = None,
                 max_age_hours: float = 24):
        self.root = Path(root) if root else root_dir()
        self.llm = llm
        self.comparison_dir = Path(comparison_dir or os.environ.get("TEAMF_COMPARISON_DIR", "data/comparisons"))
        self.max_age_hours = max_age_hours

    def collect_products(self, source: str, source_url: str, limit: int) -> list[Product]:
        if source != "oliveyoung":
            raise CollectionError(f"지원하지 않는 출처: {source} (현재 oliveyoung만)")
        if limit < 1:
            raise CollectionError("limit은 1 이상")
        if not is_ranking(source_url):
            raise CollectionError("올리브영 랭킹 주소(getBestList.do)가 아님")
        return read_ranking(self.root / "ranking.csv", source_url, limit, self.max_age_hours)

    def analyze_product(self, product: Product, *, feedback: str = "") -> Candidate:
        """시트를 매번 다시 읽으므로, 재분석 전에 사람이 시트를 고치면 바로 반영된다."""
        if product.source != "oliveyoung":
            raise CollectionError(f"지원하지 않는 출처: {product.source}")
        sheet, folder = load(self.root, product.product_id)
        ai, notes = None, []
        text = str(sheet.get("상세페이지_원문") or "").strip()
        if text:
            try:
                ai, notes = extract(self._llm(), text, feedback)
            except Exception as exc:  # AI가 안 돼도 사람이 적은 항목만으로 진행한다. 사유는 검토자에게 보인다.
                notes = [f"AI 추출 실패({type(exc).__name__}): 사람이 적은 항목만 사용"]
        return build_candidate(product, sheet, folder, ai=ai, notes=notes, comparison_dir=self.comparison_dir)

    def _llm(self) -> LlmFn:
        if self.llm is None:
            from app.creative.service import openai_llm  # B와 같은 호출 함수(OPENAI_API_KEY)
            self.llm = openai_llm()
        return self.llm
