"""Read-only checks of an explicitly selected product's local handoff files.

No web access, AI extraction, Candidate analysis, approval, DB write or image upload.
This checks preparation, not whether the supplied claims or rights are true.
"""
from pathlib import Path
from urllib.parse import urlsplit


def check_product(root, product_id):
    from app.collection.ranking import (
        CollectionError, is_store, parse_time, product_id_from, read_ranking, valid_id,
    )
    from app.collection.worksheet import load

    result = {"product_id": product_id, "ready": False, "errors": [], "warnings": [],
              "minimum_job_limit": None, "network_calls": 0, "ai_calls": 0}
    errors, warnings = result["errors"], result["warnings"]
    if not valid_id(product_id):
        errors.append("LIVE_PRODUCT_ID 형식이 올바르지 않습니다")
        return result
    root = Path(root)
    try:
        products = read_ranking(root / "ranking.csv",
            "https://www.oliveyoung.co.kr/store/main/getBestList.do", 100)
        index = next((i for i, p in enumerate(products) if p.product_id == product_id), None)
        if index is None:
            errors.append("선택 상품이 현재 유효한 상위 100개 후보에 없습니다. 순위를 임의 생성하지 마세요")
        else:
            result["minimum_job_limit"] = index + 1
            if index >= 20:
                warnings.append("기본 수집 상한 20으로는 선택 상품이 보이지 않습니다. minimum_job_limit 이상을 지정하세요")
    except (CollectionError, OSError, ValueError):
        errors.append("유효한 최신 ranking.csv를 읽지 못했습니다")
    try:
        sheet, folder = load(root, product_id)
    except (CollectionError, OSError, ValueError):
        errors.append("선택 상품의 product.json이 없거나 형식/상품 ID가 맞지 않습니다")
        return result
    if product_id_from(str(sheet.get("상품주소") or "")) != product_id:
        errors.append("product.json의 상품주소와 선택 상품 ID가 다릅니다")
    try:
        parse_time(str(sheet.get("확인일시") or ""))
    except ValueError:
        errors.append("product.json의 확인일시가 없거나 형식이 올바르지 않습니다")
    fields = sheet.get("항목")
    name = fields.get("상품명") if isinstance(fields, dict) else None
    if not isinstance(name, dict) or not str(name.get("값") or "").strip():
        errors.append("상품명 값이 필요합니다")
    text = str(sheet.get("상세페이지_원문") or "").strip()
    effects = sheet.get("효능")
    human = any(isinstance(row, dict) and str(row.get("이름") or "").strip()
                and str(row.get("원문") or "").strip() for row in effects) if isinstance(effects, list) else False
    if not text and not human:
        errors.append("원문이 있는 효능 또는 상세페이지_원문 자료가 필요합니다")
    if text:
        warnings.append("상세페이지 원문이 있습니다. HITL1 승인 후 AI 정리 시 비용이 발생할 수 있습니다")
    images = sheet.get("이미지")
    rows = images if isinstance(images, list) else []
    available, packshots = 0, 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        url = str(row.get("주소") or "").strip()
        parsed = urlsplit(url)
        # A's trial label is not an authorization for an external AI upload.
        if row.get("사용권") != "확인" or parsed.scheme != "https" or not parsed.hostname or is_store(url):
            continue
        filename = str(row.get("파일") or "").strip()
        if filename:
            path = (folder / filename).resolve()
            if not path.is_relative_to(folder.resolve()) or not path.is_file():
                errors.append("등록한 상품 이미지의 로컬 파일이 없거나 허용 폴더 밖입니다")
                continue
            try:
                with path.open("rb") as stream:
                    header = stream.read(8)
                if not header.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")):
                    errors.append("상품 이미지 파일이 PNG/JPEG 형식이 아닙니다")
                    continue
            except OSError:
                errors.append("상품 이미지 파일을 읽지 못했습니다")
                continue
        available += 1
        packshots += row.get("종류") == "제품정면"
    if not available:
        errors.append("사용권 확인으로 표시된 외부 https 상품 이미지가 필요합니다. 시험용 표시는 대체할 수 없습니다")
    if not packshots:
        errors.append("엔드카드용 제품정면 사진이 필요합니다(packshot 후보)")
    warnings.append("근거의 정확성·외부 AI 업로드 권한·원격 이미지 접근·최종 B 입력 검증은 별도 확인이 필요합니다")
    result["ready"] = not errors
    return result
