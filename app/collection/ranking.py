"""올리브영 랭킹 메타데이터: 브라우저로 저장하거나 복사한 목록(ranking.csv). 상세 정보는 다루지 않는다.

이 코드는 올리브영에 접속하지 않는다. ranking.csv는 clipboard.py가 만들거나 사람이 직접 적는다.
"""
from __future__ import annotations

import csv
import io
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from app.shared.schemas import Product

KST = timezone(timedelta(hours=9))
STORE = "https://www.oliveyoung.co.kr"
PRODUCT_PATH = "/store/goods/getGoodsDetail.do"
RANKING_PATH = "/store/main/getBestList.do"
COLUMNS = ("rank", "product_id", "name", "price_krw", "product_url", "image_url", "option_label", "collected_at",
           "source_url")


class CollectionError(RuntimeError):
    """수집·분석 실패. 빈 결과([])와 구분한다."""


def is_store(url: str, *domains: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in domains or ("oliveyoung.co.kr", "oliveyoung.com"))


def valid_id(pid: str) -> bool:
    """올리브영 상품 번호(goodsNo): 영문 대문자 1개와 숫자 12개."""
    return bool(re.fullmatch(r"[A-Z][0-9]{12}", pid))


def product_url(pid: str) -> str:
    return f"{STORE}{PRODUCT_PATH}?goodsNo={pid}"


def product_id_from(url: str) -> str:
    if not is_store(url, "oliveyoung.co.kr") or urlsplit(url).path != PRODUCT_PATH:
        return ""
    pid = parse_qs(urlsplit(url).query).get("goodsNo", [""])[0]
    return pid if valid_id(pid) else ""


def is_ranking(url: str) -> bool:
    return is_store(url, "oliveyoung.co.kr") and urlsplit(url).path == RANKING_PATH


def parse_time(value: str) -> datetime:
    """시간대가 없으면 한국 시간으로 본다."""
    when = datetime.fromisoformat(value.strip())
    return when if when.tzinfo else when.replace(tzinfo=KST)


def read_ranking(path: Path, source_url: str, limit: int, max_age_hours: float = 24) -> list[Product]:
    """오래된 파일은 실패로 처리한다(신규 없음으로 오해하지 않게)."""
    if not path.exists():
        raise CollectionError(f"랭킹 파일 없음: {path} "
                              "(python -m app.collection.worksheet import --file 저장한_페이지)")
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp949")  # 한국어 Windows Excel 저장
    products, seen = [], set()
    now = datetime.now(timezone.utc)
    for line, row in enumerate(csv.DictReader(io.StringIO(text)), 2):
        row = {k: (v or "").strip() for k, v in row.items() if isinstance(k, str) and not isinstance(v, list)}
        if not any(row.values()):
            continue
        try:
            in_url = product_id_from(row["product_url"])
            pid = row.get("product_id") or in_url
            if not valid_id(pid) or in_url != pid:
                raise ValueError("상품 ID 형식이 틀리거나 상품 주소와 다름")
            if pid in seen:
                raise ValueError(f"상품 ID 중복 {pid}")
            seen.add(pid)
            when = parse_time(row["collected_at"])
            if when > now + timedelta(minutes=5):
                raise ValueError("collected_at이 미래 시각")
            if now - when > timedelta(hours=max_age_hours):
                raise ValueError(f"{max_age_hours:g}시간보다 오래된 랭킹: 새로 수집 필요")
            price = re.sub(r"[,원\s]", "", row.get("price_krw", ""))
            products.append(Product(
                source="oliveyoung", product_id=pid, rank=int(row["rank"]), name=row["name"],
                price_krw=int(price) if price else None, product_url=row["product_url"],
                image_url=row.get("image_url") or None, option_label=row.get("option_label") or None,
                source_url=row.get("source_url") or source_url, collected_at=when))
        except KeyError as exc:
            raise CollectionError(f"ranking.csv에 {exc} 열 없음") from exc
        except ValueError as exc:
            raise CollectionError(f"ranking.csv {line}행: {exc}") from exc
    if not products:
        raise CollectionError("ranking.csv에 상품이 없음")
    return sorted(products, key=lambda p: p.rank)[:limit]
