"""올리브영 랭킹 HTML → ranking.csv. 브라우저로 저장한 페이지 파일 또는 클립보드를 읽고, 직접 접속하지 않는다.

브라우저는 복사한 부분의 HTML(링크 포함)을 "HTML Format"으로 함께 남긴다. 상품 번호는 그 링크에서 얻는다.
"""
from __future__ import annotations

import csv
import io
import os
import re
import sys
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

from app.collection.ranking import (COLUMNS, KST, STORE, CollectionError, is_ranking, product_id_from, product_url,
                                    read_ranking)
from app.shared.schemas import Product

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
PRICE = re.compile(r"(\d{1,3}(?:,\d{3})+|\d+)\s*원")


def read_clipboard() -> bytes:
    if sys.platform != "win32":
        raise CollectionError("클립보드 가져오기는 Windows에서만 지원")
    import ctypes
    from ctypes import wintypes as w

    user, kernel = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    user.RegisterClipboardFormatW.argtypes, user.RegisterClipboardFormatW.restype = [w.LPCWSTR], w.UINT
    user.OpenClipboard.argtypes = [w.HWND]
    user.GetClipboardData.argtypes, user.GetClipboardData.restype = [w.UINT], w.HANDLE
    kernel.GlobalLock.argtypes, kernel.GlobalLock.restype = [w.HGLOBAL], w.LPVOID
    kernel.GlobalUnlock.argtypes = [w.HGLOBAL]
    kernel.GlobalSize.argtypes, kernel.GlobalSize.restype = [w.HGLOBAL], ctypes.c_size_t
    if not user.OpenClipboard(None):
        raise CollectionError("다른 프로그램이 클립보드를 사용 중: 다시 실행")
    try:
        handle = user.GetClipboardData(user.RegisterClipboardFormatW("HTML Format"))
        pointer = kernel.GlobalLock(handle) if handle else None
        if not pointer:
            raise CollectionError("클립보드에 브라우저에서 복사한 내용이 없음")
        try:
            return ctypes.string_at(pointer, kernel.GlobalSize(handle))
        finally:
            kernel.GlobalUnlock(handle)
    finally:
        user.CloseClipboard()


class _Cards(HTMLParser):
    """상품 링크가 나오면 다음 상품 링크 전까지의 글자를 그 상품의 것으로 모은다."""

    def __init__(self):
        super().__init__()
        self.cards: dict[str, list[tuple[str, bool, str]]] = {}  # 상품 ID → (글자, 링크 안인지, class들)
        self.stack: list[tuple[str, str]] = []
        self.current = ""

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "a":
            pid = product_id_from(urljoin(STORE, values.get("href") or ""))
            if pid:
                self.current = pid
                self.cards.setdefault(pid, [])
        if tag not in VOID:
            self.stack.append((tag, values.get("class") or ""))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        text = re.sub(r"\s+", " ", data).strip()
        if text and self.current and not any(t in ("script", "style") for t, _ in self.stack):
            self.cards[self.current].append((text, any(t == "a" for t, _ in self.stack),
                                             " ".join(c for _, c in self.stack)))


def _name(parts) -> str:
    named = [t for t, _, css in parts if "tx_name" in css.split()]
    linked = [t for t, inside, _ in parts if inside and re.search(r"[A-Za-z가-힣]", t)]
    return named[0] if named else max(linked, key=len, default="")


def _price(parts, name: str) -> int | None:
    """할인가가 정가 뒤에 나오므로 마지막 금액을 쓴다. 상품명 속 숫자는 보지 않는다."""
    current = " ".join(t for t, _, css in parts if "tx_cur" in css.split())
    found = PRICE.findall(current) or PRICE.findall(" ".join(t for t, _, _ in parts if t != name))
    return int(found[-1].replace(",", "")) if found else None


def parse(raw: bytes, now: datetime, page_url: str = "") -> tuple[list[Product], str]:
    """HTML → 상품 목록과 순위 근거. page_url이 있으면 저장한 페이지 전체, 없으면 클립보드로 본다.

    하나라도 이름을 못 읽으면 순위가 틀어질 수 있어 전체를 거절한다."""
    text = raw.rstrip(b"\0").decode("utf-8", "replace")
    match = re.search(r"^SourceURL:(\S+)", text[:text.find("<")], re.M)
    source = page_url or (match[1] if match else "")
    if not is_ranking(source):
        raise CollectionError("올리브영 랭킹 화면(getBestList.do)에서 복사한 내용이 아님. "
                              "Chrome 또는 Edge에서 랭킹 목록을 복사")
    parser = _Cards()
    parser.feed(text[text.find("<"):])
    parser.close()
    if not parser.cards:
        raise CollectionError("복사한 내용에 상품 링크가 없음: 상품 사진과 이름을 포함해 다시 선택")
    # 화면의 순위 숫자는 상품마다 있고 순서대로 커질 때만 믿는다. 아니면 복사한 순서를 쓴다.
    badges = [int(p[0][0]) if p and re.fullmatch(r"0*[1-9]\d{0,2}", p[0][0]) else 0 for p in parser.cards.values()]
    shown = all(badges) and all(a < b for a, b in zip(badges, badges[1:]))
    if page_url and not (shown and badges[0] == 1):
        raise CollectionError("저장한 페이지에서 1위부터의 순위를 읽지 못함: 화면 구조 변경 또는 차단 확인 필요")
    products = []
    for order, (pid, parts) in enumerate(parser.cards.items(), 1):
        name = _name(parts)
        if not name:
            raise CollectionError(f"{order}번째 상품({pid}) 이름을 읽지 못함: 목록을 다시 선택해 복사")
        products.append(Product(source="oliveyoung", product_id=pid, rank=badges[order - 1] if shown else order,
                                name=name, price_krw=_price(parts, name), product_url=product_url(pid),
                                source_url=source, collected_at=now))
    return products, "화면의 순위 숫자" if shown else "복사한 순서(목록 맨 위부터 복사해야 맞음)"


def import_ranking(root: Path, raw: bytes, now: datetime | None = None,
                   page_url: str = "") -> tuple[list[Product], str]:
    """검사를 통과한 뒤에만 ranking.csv를 바꾸고, 이전 파일은 이름에 시각을 붙여 남긴다."""
    now = now or datetime.now(KST)
    products, basis = parse(raw, now, page_url)
    out = io.StringIO()
    writer = csv.DictWriter(out, COLUMNS, lineterminator="\r\n")
    writer.writeheader()
    for p in products:
        row = p.model_dump(mode="json")
        writer.writerow({k: "" if row[k] is None else row[k] for k in COLUMNS})
    root.mkdir(parents=True, exist_ok=True)
    path, draft = root / "ranking.csv", root / "ranking.csv.tmp"
    draft.write_bytes(out.getvalue().encode("utf-8-sig"))
    saved = read_ranking(draft, str(products[0].source_url), len(products))
    if path.exists():
        os.replace(path, root / f"ranking-{now:%Y%m%d-%H%M%S-%f}.csv")
    os.replace(draft, path)
    return saved, basis
