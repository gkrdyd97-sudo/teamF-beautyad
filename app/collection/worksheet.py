"""상품 정보 시트: docs/shorts-template.pdf에서 담당이 A인 항목을 그대로 옮긴 JSON 양식.

사람이 올리브영 상품 페이지를 직접 보고 채운다. 이 코드는 올리브영에 접속하지 않는다.
  python -m app.collection.worksheet import --file 페이지  저장한 랭킹 페이지를 ranking.csv로(파일이 없으면 클립보드)
  python -m app.collection.worksheet ranking        빈 랭킹 CSV 양식 만들기(직접 적을 때)
  python -m app.collection.worksheet new 상품주소    상품 시트 만들기
  python -m app.collection.worksheet check 상품ID    빠진 항목 확인(AI 호출 없음)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from app.collection.ranking import (COLUMNS, KST, RANKING_PATH, STORE, CollectionError, parse_time, product_id_from,
                                    product_url, valid_id)
from app.shared.schemas import Product

# 시트 항목 → (특징 ID, 대본에 넘길 이름표). 제형은 B의 제형 판단이 마지막 단어를 쓰므로 맨 뒤에 둔다.
FIELDS = {
    "상품명": ("NAME", "상품명"), "브랜드명": ("BRAND", "브랜드"), "용량": ("VOLUME", "용량"),
    "타깃": ("TARGET", "타깃"), "브랜드톤": ("TONE", "브랜드 톤"),
    # '대표색'은 B에서 상품 색상 옵션을 뜻한다. 브랜드 색과 섞이지 않게 이름을 다르게 쓴다.
    "브랜드색": ("BRANDCOLOR", "브랜드 색"),
    "추천피부타입": ("SKIN", "추천 피부 타입·고민"),
    "후기사용감": ("REVIEW", "후기 사용감(참고용, 경험담 사용 금지)"),
    "색상옵션": ("SHADES", "색상 옵션"), "대표색상": ("HEROSHADE", "대표색"),
    "용기설명": ("CONTAINER", "용기 색·모양"), "색질감": ("TEXTURE", "제형 색·질감"),
    "사용법": ("USAGE", "사용법"), "제형종류": ("FORM", "제형"),
}
OPTIONAL = {"색상옵션", "대표색상"}  # 색상이 여러 개인 상품만
FUNCTIONAL = ("미백", "주름", "자외선")
RIGHTS = ("확인", "미확인", "시험용")  # 시험용: 사용권 확인 없이 내부 시험에만 쓰는 이미지
REVIEWS = ("내부 참고", "광고 검토 대상", "제외")
COMPARISONS = {"전후사진": "photo", "설명도": "diagram", "시험그래프": "graph"}


def root_dir() -> Path:
    return Path(os.environ.get("TEAMF_COLLECTION_DIR", "data/collection/oliveyoung"))


def blank(pid: str, url: str) -> dict:
    quote = {"원문": "", "위치": ""}
    return {
        "_안내": ["원문은 상세페이지 문구를 그대로 적는다. 위치는 '상세 이미지 3번째'처럼 다시 찾을 수 있게 적는다.",
                "효능은 중요한 순서로 적는다. 첫 번째가 대표 효능이 된다.",
                "비교자료가 없으면 비교자료를 []로 둔다. 선택값은 docs/collection.md 참고."],
        "상품ID": pid, "상품주소": url, "작성자": "", "확인일시": datetime.now(KST).isoformat(timespec="minutes"),
        "상세페이지_원문": "",
        "항목": {name: {"값": "", **quote} for name in FIELDS},
        "효능": [{"이름": "", **quote, "근거특징": [{"내용": "", **quote}]}],
        "인증시험": [dict(quote)],
        "기능성인증": {name: {"인증": False, **quote} for name in FUNCTIONAL},
        "이미지": [{"종류": "제품정면", "주소": "", "원본주소": "", "파일": "", "설명": "", "사용권": "미확인"}],
        "비교자료": [{"이미지ID": "", "유형": "", "파일": "", "주소": "", "원본주소": "", "위치": "",
                  "왼쪽": "", "오른쪽": "", "사용전시점": "", "사용후시점": "", "촬영조건": "", "보정여부": "",
                  "시험정보": "", "근거효능": "", "주석원문": "", "사용권": "미확인", "검토결과": "내부 참고"}],
    }


def folder_for(root: Path, pid: str) -> Path:
    if not valid_id(pid):
        raise CollectionError("올리브영 상품 ID는 A000000123456 형식이어야 함")
    return root / pid


def load(root: Path, pid: str) -> tuple[dict, Path]:
    folder = folder_for(root, pid)
    path = folder / "product.json"
    if not path.exists():
        raise CollectionError(f"상품 정보 시트 없음: {path} (python -m app.collection.worksheet new {pid})")
    try:
        sheet = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        raise CollectionError(f"시트 JSON 형식 오류: {exc}") from exc
    if not isinstance(sheet, dict) or str(sheet.get("상품ID")) != pid:
        raise CollectionError("시트의 상품ID가 선택 상품과 다름")
    return sheet, folder


def write_new(path: Path, text: str, encoding: str = "utf-8") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding=encoding, newline="") as f:  # 작성 중인 파일을 덮어쓰지 않는다
            f.write(text)
    except FileExistsError:
        raise CollectionError(f"이미 있음(덮어쓰지 않음): {path}") from None


def main(argv: list[str] | None = None) -> int:
    from app.collection.analysis import build_candidate
    from app.collection.clipboard import import_ranking, read_clipboard

    parser = argparse.ArgumentParser(description="A 상품 정보 시트")
    parser.add_argument("command", choices=["import", "ranking", "new", "check"])
    parser.add_argument("product", nargs="?", default="", help="올리브영 상품 주소 또는 상품 ID")
    parser.add_argument("--file", default="", help="import: 브라우저로 저장한 랭킹 페이지(없으면 클립보드)")
    args = parser.parse_args(argv)
    root = root_dir()
    try:
        if args.command == "import":
            if args.file:
                saved = Path(args.file)
                # 파일이 저장된 시각을 수집 시각으로 써서, 예전 파일이 새 랭킹으로 보이지 않게 한다.
                when = datetime.fromtimestamp(saved.stat().st_mtime, KST)
                products, basis = import_ranking(root, saved.read_bytes(), when, STORE + RANKING_PATH)
            else:
                products, basis = import_ranking(root, read_clipboard())
            for p in products:
                price = f"{p.price_krw:,}원" if p.price_krw is not None else "가격 없음"
                print(f"{p.rank:>3}  {p.product_id}  {p.name}  {price}")
            print(f"{len(products)}개 저장: {root / 'ranking.csv'}\n순위 기준: {basis}. 화면과 같은지 확인하세요.")
            return 0
        if args.command == "ranking":
            path = root / "ranking.csv"
            write_new(path, ",".join(COLUMNS) + "\r\n", "utf-8-sig")
            print(path)
            return 0
        pid = product_id_from(args.product) or args.product
        folder = folder_for(root, pid)
        if args.command == "new":
            write_new(folder / "product.json", json.dumps(blank(pid, product_url(pid)), ensure_ascii=False, indent=2))
            print(folder / "product.json")
            return 0
        sheet, folder = load(root, pid)
        name = str(sheet.get("항목", {}).get("상품명", {}).get("값") or "").strip()
        if not name:
            raise CollectionError("상품명 값 없음")
        product = Product(source="oliveyoung", product_id=pid, rank=1, name=name, product_url=sheet["상품주소"],
                          source_url=sheet["상품주소"], collected_at=parse_time(sheet["확인일시"]))
        candidate = build_candidate(product, sheet, folder)
        print(f"자료 준비도 {candidate.ad_fit_score:g}점\n{candidate.reason}")
        for f in candidate.features:
            print(f"  {f.feature_id}: {f.claim}")
        for i in candidate.detail.images:
            print(f"  {i.image_id}")
        return 0
    except (CollectionError, OSError, ValueError, KeyError, AttributeError) as exc:
        print(f"확인 필요: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    raise SystemExit(main())
