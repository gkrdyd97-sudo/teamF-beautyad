"""A 담당 화면: 랭킹 목록 → 상품 정보 시트 → 분석 결과 확인 → HITL 1·2 승인.

실행: uv run --locked --env-file .env --group ui streamlit run app/collection/ui.py --server.address 127.0.0.1
승인은 C의 API(app/collection/server.py로 실행)에 요청만 보낸다. 검증·기록·다음 단계 실행은 서버가 한다.
올리브영에 접속하지 않으므로 이미지도 상품 폴더에 저장된 파일만 보여 준다.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import httpx
import pandas as pd
import streamlit as st

ROOT = str(Path(__file__).resolve().parents[2])
if ROOT not in sys.path:  # streamlit으로 직접 실행해도 app 패키지를 찾는다
    sys.path.insert(0, ROOT)

from app.api import client as api_client
from app.collection.analysis import _local_image, _rows, build_candidate
from app.collection.clipboard import import_ranking, read_clipboard
from app.collection.ranking import KST, RANKING_PATH, STORE, CollectionError, parse_time, product_url, read_ranking, valid_id
from app.collection.service import BeautyCollection
from app.collection.worksheet import COMPARISONS, FIELDS, FUNCTIONAL, REVIEWS, RIGHTS, blank, load, root_dir, write_new
from app.creative.effects import EFFECTS
from app.shared.contracts import content_hash
from app.shared.schemas import Candidate, Product

RANKING_URL = STORE + RANKING_PATH
ERRORS = (CollectionError, OSError, ValueError, KeyError, AttributeError)
QUOTE = ["원문", "위치"]
IMAGE_KINDS = ["제품정면", "사용컷", "패키지", "홍보"]


# --- 시트 ↔ 표 변환 -------------------------------------------------------

def frame(rows: list[dict], columns: list[str]) -> pd.DataFrame:
    """시트에 사람이 추가한 열도 버리지 않고 함께 보여 준다."""
    columns = list(dict.fromkeys([*columns, *(k for r in rows for k in r)]))
    data = [{c: r[c] if isinstance(r.get(c), (bool, int)) else str(r.get(c) or "") for c in columns} for r in rows]
    return pd.DataFrame(data, columns=columns, dtype=object)


def records(table: pd.DataFrame) -> list[dict]:
    """빈 칸은 ""로 바꾸고 글자가 하나도 없는 행은 뺀다."""
    out = []
    for row in table.to_dict("records"):
        row = {k: "" if pd.isna(v) else v.strip() if isinstance(v, str) else v for k, v in row.items()}
        if any(isinstance(v, str) and v for v in row.values()):
            out.append(row)
    return out


def split_effects(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    effects = [{"순서": i, **{k: v for k, v in r.items() if k != "근거특징"}} for i, r in enumerate(rows, 1)]
    support = [{"효능": r.get("이름", ""), **s} for r in rows for s in _rows(r.get("근거특징"))]
    return effects, [s for s in support if any(v for k, v in s.items() if k != "효능")]


def join_effects(effects: list[dict], support: list[dict]) -> list[dict]:
    names = [r["이름"] for r in effects]
    if "" in names:
        raise CollectionError("효능 이름이 비어 있는 행이 있음")
    if len(set(names)) != len(names):
        raise CollectionError("같은 효능이 두 번 있음")
    lost = sorted({s["효능"] or "(빈 칸)" for s in support} - set(names))
    if lost:
        raise CollectionError(f"근거 특징의 효능이 효능 표에 없음: {', '.join(lost)}")
    ordered = sorted(effects, key=lambda r: r["순서"] if isinstance(r["순서"], (int, float)) else 999)
    return [{**{k: v for k, v in r.items() if k != "순서"},
             "근거특징": [{k: v for k, v in s.items() if k != "효능"} for s in support if s["효능"] == r["이름"]]}
            for r in ordered]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save_sheet(path: Path, sheet: dict, loaded: str) -> str:
    """화면을 연 뒤 다른 사람이나 Claude가 파일을 고쳤으면 덮어쓰지 않는다."""
    if digest(path) != loaded:
        raise CollectionError("화면을 연 뒤 시트 파일이 바뀜: 저장하지 않음. 다시 불러온 뒤 수정하세요")
    parse_time(str(sheet["확인일시"]))
    draft = path.with_name(path.name + ".tmp")
    draft.write_text(json.dumps(sheet, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(draft, path)
    return digest(path)


def save_image(folder: Path, name: str, content: bytes) -> str:
    if not content.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")):
        raise CollectionError(f"PNG/JPEG 파일이 아님: {name}")
    target = folder / "images" / Path(name.replace("\\", "/")).name
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("xb") as f:
            f.write(content)
    except FileExistsError:
        raise CollectionError(f"같은 이름의 사진이 있음(덮어쓰지 않음): {target.name}") from None
    return target.relative_to(folder).as_posix()


# --- 1. 랭킹 목록 ---------------------------------------------------------

def read_products(root: Path) -> tuple[list[Product], str]:
    """상품 목록과 경고. 24시간이 지난 목록은 시트 작업용으로만 보여 준다."""
    try:
        return BeautyCollection(root=root).collect_products("oliveyoung", RANKING_URL, 1000), ""
    except CollectionError as exc:
        try:
            return read_ranking(root / "ranking.csv", RANKING_URL, 1000, max_age_hours=24 * 3650), str(exc)
        except CollectionError:
            return [], str(exc)


def ranking_tab(root: Path, products: list[Product], warning: str) -> None:
    page = root / "page.html"
    left, right = st.columns(2)
    with left:
        ready = page.exists()
        if ready:
            # 저장된 시각을 수집 시각으로 써서 예전 파일이 새 랭킹으로 보이지 않게 한다.
            when = datetime.fromtimestamp(page.stat().st_mtime, KST)
            st.caption(f"{page} · 저장 시각 {when:%Y-%m-%d %H:%M}")
        else:
            st.caption(f"저장한 페이지 없음: {page}")
        by_page = st.button("저장한 페이지 가져오기", disabled=not ready)
    with right:
        st.caption("Chrome·Edge에서 랭킹 목록을 맨 위부터 복사한 뒤 누르세요.")
        by_clip = st.button("클립보드에서 가져오기", disabled=sys.platform != "win32")
    if by_page or by_clip:
        try:
            saved, basis = (import_ranking(root, page.read_bytes(), when, RANKING_URL) if by_page
                            else import_ranking(root, read_clipboard()))
            st.session_state["flash"] = f"{len(saved)}개 저장. 순위 기준: {basis}. 화면과 같은지 확인하세요."
            st.rerun()
        except ERRORS as exc:
            st.error(f"가져오지 못함. 기존 목록은 그대로입니다: {exc}")
    if warning:
        st.warning(f"지금 이 목록으로 작업을 시작하면 실패합니다: {warning}")
    if not products:
        return
    st.caption(f"{len(products)}개 · 수집 {products[0].collected_at.astimezone(KST):%Y-%m-%d %H:%M}")
    st.caption("행 왼쪽의 선택 칸을 누르면 그 상품이 아래 HITL 1과 다른 탭에서 선택됩니다.")
    st.dataframe([{"순위": p.rank, "상품명": p.name, "가격(원)": p.price_krw,
                   "시트": "있음" if (root / p.product_id / "product.json").exists() else "",
                   "상품 ID": p.product_id, "상품 페이지": str(p.product_url)} for p in products],
                 hide_index=True, column_config={"상품 페이지": st.column_config.LinkColumn(display_text="열기")},
                 key="ranking_rows", selection_mode="single-row",
                 on_select=lambda: pick_row([p.product_id for p in products]))
    with_api(lambda api: product_panel(api, root, products, warning))
    st.download_button("상품 목록 JSON 받기", file_name="products.json", mime="application/json",
                       data=json.dumps([p.model_dump(mode="json") for p in products], ensure_ascii=False, indent=2))


def pick_row(ids: list[str]) -> None:
    """표에서 고른 행을 화면 위의 상품 선택에 반영한다."""
    rows = st.session_state["ranking_rows"]["selection"]["rows"]
    if rows and rows[0] < len(ids):
        st.session_state["pid"] = ids[rows[0]]


def product_panel(api: api_client.BeautyClient, root: Path, products: list[Product], warning: str) -> None:
    """HITL 1: 랭킹 목록 바로 아래에서 작업을 시작하고 상품을 승인한다."""
    start_job(api, products, warning)
    jobs = {j["job_id"]: j for j in api.call("GET", "/jobs?limit=100")["jobs"]}
    shown = st.session_state.pop("hitl1_job", None)
    if shown in jobs and not _choosing(jobs[shown]):  # 방금 처리한 작업을 다음 탭에서 이어서 보여 준다
        st.session_state["job"] = shown
    current = st.session_state.get("job")
    waiting = [j for j in jobs if _choosing(jobs[j])]
    if not waiting:
        st.info("상품 선택을 기다리는 작업이 없습니다. '새 작업 시작'을 누르면 여기에서 상품을 승인할 수 있습니다.")
        return
    job_id = current if current in waiting else waiting[0]
    st.session_state["hitl1_job"] = job_id
    product_review(api, root, job_id, jobs[job_id]["review"], st.session_state.get("pid"))
    st.caption(f"작업 {job_id}" + (f" · 상품 선택 대기 {len(waiting)}개" if len(waiting) > 1 else ""))


def _choosing(snap: dict) -> bool:
    return bool(snap["review"]) and snap["review"]["stage"] == "product"


# --- 2. 상품 정보 시트 ----------------------------------------------------

def choice(label: str, options, rows: list[dict], default=None):
    """시트에 이미 적힌 값이 선택지에 없어도 지우지 않는다."""
    values = dict.fromkeys([*options, *(str(r.get(label)) for r in rows if r.get(label))])
    return st.column_config.SelectboxColumn(options=list(values), default=default)


def sheet_tab(root: Path, pid: str) -> None:
    path = root / pid / "product.json"
    if not path.exists():
        st.info("이 상품의 시트가 아직 없습니다.")
        if st.button("시트 만들기", type="primary"):
            try:
                write_new(path, json.dumps(blank(pid, product_url(pid)), ensure_ascii=False, indent=2))
                st.rerun()
            except ERRORS as exc:
                st.error(str(exc))
        return
    slot = f"sheet:{pid}"
    try:
        if slot not in st.session_state:
            st.session_state[slot] = (digest(path), load(root, pid)[0])
        loaded, sheet = st.session_state[slot]
        changed = digest(path) != loaded
    except ERRORS as exc:
        st.error(str(exc))
        return
    if changed:
        st.warning("화면을 연 뒤 시트 파일이 바뀌었습니다. 다시 불러오면 저장하지 않은 입력은 사라집니다.")
        if st.button("다시 불러오기"):
            del st.session_state[slot]
            st.rerun()
    folder = path.parent
    photo_box(folder, sheet, pid)

    key = f"{pid}:{loaded}:"  # 저장하면 표를 새 파일 내용으로 다시 만든다
    files = ["", *sorted(f.relative_to(folder).as_posix() for f in folder.rglob("*")
                         if f.suffix.lower() in (".png", ".jpg", ".jpeg"))]
    images, comparisons = _rows(sheet.get("이미지")), _rows(sheet.get("비교자료"))
    effects, support = split_effects(_rows(sheet.get("효능")))
    fields = sheet.get("항목") if isinstance(sheet.get("항목"), dict) else {}
    certified = sheet.get("기능성인증") if isinstance(sheet.get("기능성인증"), dict) else {}

    def named(source, name):
        return source[name] if isinstance(source.get(name), dict) else {}

    with st.form(key + "form", enter_to_submit=False):
        a, b = st.columns(2)
        author = a.text_input("작성자", str(sheet.get("작성자") or ""), key=key + "author")
        when = b.text_input("확인일시", str(sheet.get("확인일시") or ""), key=key + "when",
                            help="상품 페이지를 본 시각. 예: 2026-12-29T14:00+09:00")
        st.subheader("항목")
        st.caption("원문은 상세페이지 문구를 그대로 적습니다. 원문이 없으면 담당자가 판단한 값으로 표시됩니다.")
        item_rows = [{"항목": n, "값": "", **named(fields, n)} for n in dict.fromkeys([*FIELDS, *fields])]
        item_table = st.data_editor(frame(item_rows, ["항목", "값", *QUOTE]), key=key + "items", hide_index=True,
                                    disabled=["항목"], height="content")
        st.subheader("효능")
        st.caption("순서가 가장 작은 효능이 대표 효능입니다. 원문이 없는 효능은 분석에서 빠집니다.")
        effect_table = st.data_editor(
            frame(effects, ["순서", "이름", *QUOTE]), key=key + "effects", num_rows="dynamic", hide_index=True,
            column_config={"순서": st.column_config.NumberColumn(min_value=1, step=1, width="small"),
                           "이름": choice("이름", EFFECTS, effects)})
        st.caption("효능별 근거 특징·성분")
        support_table = st.data_editor(
            frame(support, ["효능", "내용", *QUOTE]), key=key + "support", num_rows="dynamic", hide_index=True,
            column_config={"효능": choice("효능", EFFECTS, support)})
        st.subheader("인증·시험 문구")
        test_table = st.data_editor(frame(_rows(sheet.get("인증시험")), QUOTE), key=key + "tests",
                                    num_rows="dynamic", hide_index=True)
        st.caption("기능성 인증: 인증 표시와 원문이 모두 있어야 미백·주름·자외선 문구를 쓸 수 있습니다.")
        cert_rows = [{"기능": n, **named(certified, n), "인증": named(certified, n).get("인증") is True}
                     for n in dict.fromkeys([*FUNCTIONAL, *certified])]
        cert_table = st.data_editor(frame(cert_rows, ["기능", "인증", *QUOTE]), key=key + "certs", hide_index=True,
                                    disabled=["기능"],
                                    column_config={"인증": st.column_config.CheckboxColumn(default=False)})
        st.subheader("이미지")
        st.caption("시험용은 내부 시험에만 쓰며 파일이 필요합니다. 확인은 올리브영이 아닌 https 주소가 필요합니다.")
        image_table = st.data_editor(
            frame(images, ["종류", "주소", "원본주소", "파일", "설명", "사용권"]), key=key + "images",
            num_rows="dynamic", hide_index=True,
            column_config={"종류": choice("종류", IMAGE_KINDS, images), "파일": choice("파일", files, images),
                           "사용권": choice("사용권", RIGHTS, images, "미확인")})
        st.subheader("비교자료")
        st.caption("전후 사진·설명도가 없으면 비워 두세요.")
        comparison_table = st.data_editor(
            frame(comparisons, list(blank(pid, "")["비교자료"][0])), key=key + "comparisons", num_rows="dynamic",
            hide_index=True,
            column_config={"유형": choice("유형", [*COMPARISONS, "없음"], comparisons),
                           "파일": choice("파일", files, comparisons),
                           "근거효능": choice("근거효능", EFFECTS, comparisons),
                           "사용권": choice("사용권", RIGHTS, comparisons, "미확인"),
                           "검토결과": choice("검토결과", REVIEWS, comparisons, "내부 참고")})
        st.subheader("상세페이지 원문 (선택)")
        source = st.text_area("붙여 넣으면 분석할 때 AI가 항목별로 나눕니다. 위에 직접 적은 값이 우선합니다.",
                              str(sheet.get("상세페이지_원문") or ""), key=key + "source", height=160)
        submitted = st.form_submit_button("시트 저장", type="primary")
    if submitted:
        try:
            new = copy.deepcopy(sheet)
            new.update({
                "작성자": author.strip(), "확인일시": when.strip(), "상세페이지_원문": source,
                "항목": {r.pop("항목"): r for r in records(item_table)},
                "효능": join_effects(records(effect_table), records(support_table)),
                "인증시험": records(test_table),
                "기능성인증": {r.pop("기능"): r for r in records(cert_table)},
                "이미지": records(image_table), "비교자료": records(comparison_table)})
            st.session_state[slot] = (save_sheet(path, new, loaded), new)
            st.session_state["flash"] = "시트를 저장했습니다. 분석 결과 탭에서 확인하세요."
            st.rerun()
        except ERRORS as exc:
            st.error(f"저장하지 않음: {exc}")


def photo_box(folder: Path, sheet: dict, pid: str) -> None:
    with st.expander("상품 사진 파일"):
        uploads = st.file_uploader("PNG/JPEG 추가", type=["png", "jpg", "jpeg"], accept_multiple_files=True,
                                   key=f"upload:{pid}")
        if st.button("상품 폴더에 저장", disabled=not uploads):
            for item in uploads:
                try:
                    st.success(f"저장: {save_image(folder, item.name, item.getvalue())}. 이미지 표의 '파일'에서 고르세요.")
                except ERRORS as exc:
                    st.error(str(exc))
        shown = [(r, data) for r in _rows(sheet.get("이미지"))
                 if (data := _local_image(folder, str(r.get("파일") or "")))]
        for column, (row, data) in zip(st.columns(4) * (len(shown) // 4 + 1), shown):
            column.image(data, caption=f"{row.get('파일')} · {row.get('종류')} · {row.get('사용권')}")


# --- 3. 분석 결과 ---------------------------------------------------------

def analysis_tab(root: Path, product: Product | None, pid: str) -> None:
    path = root / pid / "product.json"
    if not path.exists():
        st.info("먼저 상품 시트를 만들고 채우세요.")
        return
    try:
        sheet, folder = load(root, pid)
        ranked = product is not None
        if product is None:  # worksheet check와 같은 방식. 순위를 모르므로 결과 파일은 내보내지 않는다.
            name = str(sheet.get("항목", {}).get("상품명", {}).get("값") or "").strip()
            if not name:
                raise CollectionError("상품명 값 없음")
            product = Product(source="oliveyoung", product_id=pid, rank=1, name=name, product_url=product_url(pid),
                              source_url=product_url(pid), collected_at=parse_time(str(sheet.get("확인일시"))))
            st.info("현재 랭킹에 없는 상품입니다. 시트 점검만 할 수 있습니다.")
        has_text = bool(str(sheet.get("상세페이지_원문") or "").strip())
        slot, state = f"result:{pid}", digest(path)
        if has_text and ranked:
            st.caption("아래는 사람이 적은 항목만 점검한 결과입니다. AI 정리까지 보려면 실행하세요.")
            feedback = st.text_input("AI에게 줄 재분석 사유 (선택)", key=f"feedback:{pid}")
            if st.button("AI 포함 분석 실행 · OpenAI 비용 발생", type="primary"):
                st.session_state.pop(slot, None)
                with st.spinner("분석 중"):
                    result = BeautyCollection(root=root).analyze_product(product, feedback=feedback)
                st.session_state[slot] = (state, result)
        saved = st.session_state.get(slot)
        if saved and saved[0] == state:  # 시트를 고치면 이전 AI 결과는 쓰지 않는다
            st.success("AI 포함 분석 결과")
            candidate = saved[1]
        else:
            candidate = build_candidate(product, sheet, folder)
    except ERRORS as exc:
        st.error(f"분석할 수 없음: {exc}")
        return
    show_candidate(candidate, sheet, folder)
    if ranked:
        st.download_button("분석 결과 JSON 받기", candidate.model_dump_json(indent=2), f"candidate-{pid}.json",
                           "application/json")
    st.caption("미리 보기입니다. 승인 탭에서 상품을 승인하면 시트를 다시 읽어 새로 분석합니다.")


def show_candidate(candidate: Candidate, sheet: dict, folder: Path) -> None:
    a, b, c = st.columns(3)
    a.metric("자료 준비도", f"{candidate.ad_fit_score:g}%", help="준비 목록을 채운 비율. 광고 효과 예측이 아닙니다.")
    b.metric("특징", len(candidate.features))
    c.metric("이미지", len(candidate.detail.images))
    notes = candidate.reason.split("\n")[1:]
    if notes:
        st.warning("확인할 내용\n" + "".join(f"\n- {n}" for n in notes))
    evidence = {e.evidence_id: e for e in candidate.detail.evidence}
    st.subheader("특징과 근거")
    st.dataframe([{"특징 ID": f.feature_id, "특징": f.claim,
                   "근거": " / ".join(evidence[i].excerpt for i in f.evidence_ids),
                   "위치": " / ".join(evidence[i].locator for i in f.evidence_ids),
                   "구분": "담당자 판단" if all(evidence[i].source_type == "manual" for i in f.evidence_ids) else "원문"}
                  for f in candidate.features], hide_index=True, height="content")
    st.subheader("이미지")
    local = {}
    for row in [*_rows(sheet.get("이미지")), *_rows(sheet.get("비교자료"))]:
        if data := _local_image(folder, str(row.get("파일") or "")):
            local[f"sha256:{hashlib.sha256(data).hexdigest()}"] = data
    for image in candidate.detail.images:
        source = evidence[image.evidence_ids[0]]
        left, right = st.columns([1, 3])
        if source.asset_ref in local:
            left.image(local[source.asset_ref])
        else:
            left.caption("저장된 파일 없음")
        right.text(f"{image.image_id}\n{source.excerpt}\n{source.locator}")


# --- 4. 승인 (HITL 1·2) ---------------------------------------------------

def send(api: api_client.BeautyClient, job_id: str, review: dict, **choices) -> None:
    """요청 ID를 내용에서 만들어, 응답을 못 받고 다시 눌러도 같은 요청으로 처리되게 한다."""
    body = {k: review[k] for k in ("review_id", "stage", "target_hash")} | choices
    body["request_id"] = "a-ui-" + content_hash(body)
    with st.spinner("처리 중"):
        api.call("POST", f"/jobs/{job_id}/review", body)
    st.session_state["flash"] = "검토 결과를 보냈습니다. 작업의 현재 상태를 확인하세요."
    st.rerun()


def readiness(root: Path, product: Product) -> tuple[Candidate | None, str, bool]:
    """승인 직후 분석이 실패하면 그 상품은 다시 후보로 나오지 않으므로, 승인 전에 같은 시트로 확인한다."""
    has_text = False
    try:
        sheet, folder = load(root, product.product_id)
        has_text = bool(str(sheet.get("상세페이지_원문") or "").strip())
        saved = st.session_state.get(f"result:{product.product_id}")
        if saved and saved[0] == digest(folder / "product.json"):
            return saved[1], "", has_text
        return build_candidate(product, sheet, folder), "", has_text
    except ERRORS as exc:
        hint = " 원문만 붙여 넣었다면 분석 결과 탭에서 AI 포함 분석을 먼저 실행하세요." if has_text else ""
        return None, f"{exc}{hint}", has_text


def with_api(render) -> None:
    """승인 API에 연결해 render(api)를 그린다. 서버가 꺼져 있거나 거절하면 이유를 보여 준다."""
    base = os.environ.get("TEAMF_COLLECTION_API_URL") or "http://127.0.0.1:8010"
    trigger, approver = (os.environ.get(k, "") for k in ("LOCAL_TRIGGER_TOKEN", "LOCAL_APPROVER_TOKEN"))
    if not trigger or not approver:
        st.info("승인하려면 .env의 토큰이 필요합니다. docs/collection.md의 '화면으로 하기'대로 다시 실행하세요.")
        return
    api = api_client.BeautyClient(base, trigger, approver)
    api.http.timeout = httpx.Timeout(180, connect=1)  # 승인 응답은 분석이 끝난 뒤에 온다
    try:
        render(api)
    except httpx.HTTPStatusError as exc:
        try:
            detail = exc.response.json().get("detail")
        except ValueError:
            detail = ""
        st.error(f"서버가 거절함({exc.response.status_code}): {detail or '사유 없음'}")
    except httpx.ConnectError:
        st.info(f"승인 서버({base})가 꺼져 있습니다. 다른 터미널에서 실행하세요.")
        st.code("uv run --locked --env-file .env python -m app.collection.server", language="powershell")
    except httpx.HTTPError:
        st.error("응답을 받지 못했습니다. 처리됐을 수 있으니 새로고침해 상태를 먼저 확인하세요.")
    finally:
        api.close()


def approval_tab(api: api_client.BeautyClient, root: Path) -> None:
    ids = {j["job_id"]: j for j in api.call("GET", "/jobs?limit=100")["jobs"]}
    if not ids:
        st.info("아직 작업이 없습니다. '1. 랭킹 목록' 탭에서 시작하세요.")
        return
    if st.session_state.get("job") not in ids:
        st.session_state.pop("job", None)
    job_id = st.selectbox("작업", list(ids), key="job")
    snap = ids[job_id]
    st.write(f"상태: **{snap['status']}**")
    if _choosing(snap):
        st.info("아직 상품을 고르지 않았습니다. '1. 랭킹 목록' 탭의 HITL 1에서 상품을 승인하세요.")
    elif snap["review"] and snap["review"]["stage"] == "analysis":
        analysis_review(api, root, job_id, snap["review"])
    else:
        job_result(snap)


def start_job(api: api_client.BeautyClient, products: list[Product], warning: str) -> None:
    with st.expander("새 작업 시작"):
        limit = st.number_input("후보 개수", 1, 100, 20, key="limit")
        st.caption(f"랭킹 상위 {limit}개를 후보로 등록합니다. 한 번 등록한 상품은 고르지 않아도 다음 작업에 다시 나오지 않습니다.")
        if st.button("작업 시작", disabled=not products or bool(warning)):
            body = {"source": "oliveyoung", "source_url": RANKING_URL, "limit": int(limit), "mode": "mock"}
            # 같은 랭킹·개수로 다시 누르면 새 작업을 만들지 않고 기존 작업을 돌려받는다.
            key = content_hash({**body, "ranking": [p.model_dump(mode="json") for p in products]})
            job = api.call("POST", "/jobs", {**body, "request_id": "a-ui-" + key}, trigger=True)
            st.session_state["job"] = job["job_id"]


def product_review(api: api_client.BeautyClient, root: Path, job_id: str, review: dict, pid: str | None, *,
                   local: bool = True) -> None:
    """local=False는 시트가 없는 Mock 상품용이다."""
    st.subheader("HITL 1 · 상품 선택")
    products = {p["product_id"]: Product.model_validate(p) for p in review["target"]}
    ids = list(products)
    chosen = st.selectbox("광고할 상품", ids, index=ids.index(pid) if pid in products else 0,
                          key=f"pick:{review['review_id']}:{pid}",  # 위에서 고른 상품이 바뀌면 따라간다
                          format_func=lambda x: f"{products[x].rank}위 · {products[x].name}")
    if pid and pid not in products:
        st.warning("위에서 고른 상품은 이 작업의 후보가 아닙니다. 승인하면 '광고할 상품'에 보이는 상품이 선택됩니다.")
    candidate, problem, has_text = readiness(root, products[chosen]) if local else (None, "", False)
    if not local:
        st.caption("Mock 상품이라 시트를 확인하지 않습니다.")
    elif candidate:
        st.success(f"시트 확인됨 · 자료 준비도 {candidate.ad_fit_score:g}%")
    else:
        st.warning(f"시트가 준비되지 않아 승인할 수 없습니다: {problem}")
    if has_text:
        st.caption("승인하면 상세페이지 원문 정리에 OpenAI를 호출하며 비용이 발생합니다.")
    a, b, c = st.columns(3)
    if a.button("상품 승인", type="primary", disabled=local and candidate is None):
        send(api, job_id, review, action="approve", product_id=chosen)
    if b.button("이 상품을 후보에서 제외", disabled=len(ids) < 2, help="한 작업에서 다시 고르기는 최대 3번입니다."):
        send(api, job_id, review, action="reselect", product_id=chosen)
    if c.button("작업 취소"):
        send(api, job_id, review, action="cancel")


def analysis_review(api: api_client.BeautyClient, root: Path, job_id: str, review: dict, *, local: bool = True) -> None:
    st.subheader("HITL 2 · 특징과 이미지 선택")
    target, key = review["target"], review["review_id"]
    failed = bool(target.get("analysis_unavailable"))  # 분석이 실패하면 서버가 상품 정보만 보낸다
    candidate = None if failed else Candidate.model_validate(target)
    product = Product.model_validate(target["product"]) if failed else candidate.detail.product
    st.write(product.name)
    has_text, sheet, folder = False, {}, root / product.product_id
    if local:
        try:
            sheet, folder = load(root, product.product_id)
            has_text = bool(str(sheet.get("상세페이지_원문") or "").strip())
        except ERRORS as exc:
            st.warning(f"시트를 읽지 못해 사진을 보여 줄 수 없습니다: {exc}")
    if failed:
        st.error(f"분석에 실패해 승인할 자료가 없습니다({target.get('error_code')}). "
                 "시트를 고친 뒤 재분석하거나 상품을 다시 고르세요.")
    else:
        choose_assets(api, job_id, review, candidate, sheet, folder)
    feedback = st.text_input("재분석 사유", key=f"why:{key}",
                             help="시트를 고쳐 저장한 뒤 보내면 고친 내용으로 다시 분석합니다. 상품마다 분석은 최대 3번입니다.")
    if has_text:
        st.caption("재분석하면 OpenAI를 호출하며 비용이 발생합니다.")
    a, b, c = st.columns(3)
    if a.button("재분석", disabled=not feedback.strip()):
        send(api, job_id, review, action="reanalyze", feedback=feedback.strip())
    if b.button("상품 다시 고르기"):
        send(api, job_id, review, action="reselect")
    if c.button("작업 취소"):
        send(api, job_id, review, action="cancel")


def choose_assets(api: api_client.BeautyClient, job_id: str, review: dict, candidate: Candidate, sheet: dict,
                  folder: Path) -> None:
    show_candidate(candidate, sheet, folder)
    claims = {f.feature_id: f.claim for f in candidate.features}
    labels = {i.image_id: next(e.excerpt for e in candidate.detail.evidence if e.evidence_id == i.evidence_ids[0])
              for i in candidate.detail.images}
    key = review["review_id"]
    features = st.multiselect("광고에 쓸 특징", list(claims), key=f"features:{key}",
                              format_func=lambda x: f"{x} · {claims[x]}")
    images = st.multiselect("광고에 쓸 이미지 (첫 번째가 대표)", list(labels), key=f"images:{key}",
                            default=[i for i in review.get("default_image_ids", []) if i in labels],
                            format_func=lambda x: f"{x} · {labels[x][:40]}")
    if st.button("특징·이미지 승인", type="primary", disabled=not (features and images)):
        send(api, job_id, review, action="approve", product_id=candidate.detail.product.product_id,
             feature_ids=features, image_ids=images)


def job_result(snap: dict) -> None:
    payload = snap["payload"]
    if payload.get("verified_features"):
        st.success(f"A 단계 완료: 특징 {len(payload['verified_features'])}개, 이미지 {len(payload['verified_images'])}개 승인")
        st.caption("이 서버의 대본·영상은 Mock입니다. HITL 3부터는 이 화면에서 다루지 않습니다.")
        data = {k: payload[k] for k in ("selected_product", "verified_features", "verified_images")}
        st.download_button("승인된 자료 JSON 받기", json.dumps(data, ensure_ascii=False, indent=2),
                           f"verified-{snap['job_id']}.json", "application/json")
    elif snap["status"] == "NO_NEW_PRODUCTS":
        st.info("새 상품이 없습니다. 이미 이전 작업에 등록된 상품입니다.")
    elif snap["status"] == "REJECTED":
        st.info("취소된 작업입니다.")
    else:
        st.warning(f"작업이 멈췄습니다: {payload.get('error') or snap['status']}")


def pick_product(root: Path, products: list[Product]) -> tuple[str | None, dict[str, Product]]:
    by_id = {p.product_id: p for p in products}
    others = sorted(p.parent.name for p in root.glob("*/product.json")
                    if valid_id(p.parent.name) and p.parent.name not in by_id)
    options = [*by_id, *others]
    if st.session_state.get("pid") not in options:  # 처음 가져온 뒤 빈 선택이 남지 않게 한다
        st.session_state.pop("pid", None)
    pid = st.selectbox("상품", options, key="pid", placeholder="먼저 랭킹을 가져오세요",
                       format_func=lambda x: f"{by_id[x].rank}위 · {by_id[x].name}" if x in by_id
                       else f"랭킹에 없음 · {x}")
    return pid, by_id


def main() -> None:
    st.set_page_config(page_title="상품 수집·분석", layout="wide")
    st.title("상품 수집·분석")
    if message := st.session_state.pop("flash", ""):
        st.success(message)
    root = root_dir()
    products, warning = read_products(root)
    pid, by_id = pick_product(root, products)
    ranking, sheet, analysis, approval = st.tabs(["1. 랭킹 목록", "2. 상품 시트", "3. 분석 결과", "4. 특징·이미지 승인"])
    with ranking:
        ranking_tab(root, products, warning)
    with sheet:
        sheet_tab(root, pid) if pid else st.info("먼저 랭킹을 가져오세요.")
    with analysis:
        analysis_tab(root, by_id.get(pid), pid) if pid else st.info("먼저 랭킹을 가져오세요.")
    with approval:
        with_api(lambda api: approval_tab(api, root))


if __name__ == "__main__":
    main()
