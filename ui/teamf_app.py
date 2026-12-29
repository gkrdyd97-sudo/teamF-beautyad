"""전체 업무 화면: 작업 현황 → 상품 수집·분석(A) → HITL 1~4 승인 → 결과·로그.

실행: uv run --locked --env-file .env --group ui streamlit run ui/teamf_app.py --server.address 127.0.0.1
작업과 승인은 C의 API에 요청만 보낸다. 검증·기록·다음 단계 실행은 서버가 한다.
수집·분석 메뉴는 A의 화면(app/collection/ui.py)을 그대로 불러 쓴다.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

import httpx
import streamlit as st

ROOT = str(Path(__file__).resolve().parents[1])
if ROOT not in sys.path:  # streamlit으로 직접 실행해도 app 패키지를 찾는다
    sys.path.insert(0, ROOT)

from app.api.client import BeautyClient
from app.collection import ui as collection
from app.collection.ranking import KST
from app.collection.worksheet import root_dir
from app.orchestration.graph import MAX_ANALYSIS, MAX_RESELECT, MAX_SCRIPT_REVISIONS, MAX_VIDEOS

REAL, MOCK = "실제 수집·분석", "전체 Mock"
SERVERS = {REAL: ("TEAMF_COLLECTION_API_URL", "http://127.0.0.1:8010", "app.collection.server"),
           MOCK: ("API_BASE_URL", "http://127.0.0.1:8000", "app.api")}
HOME, COLLECT, REVIEW, LOGS = PAGES = ["작업 현황", "상품 수집·분석", "승인·제작", "실행 로그·오류"]
STATUS = {
    "COLLECTING": "수집 중", "FILTERING": "중복 확인 중", "WAITING_SELECTION": "HITL 1 상품 선택 대기",
    "WAITING_ANALYSIS": "HITL 2 특징·이미지 대기", "SCRIPT_GENERATING": "대본 생성 중",
    "WAITING_SCRIPT_APPROVAL": "HITL 3 대본·비용 대기", "VIDEO_SUBMITTING": "영상 요청 중",
    "VIDEO_PROCESSING": "영상 생성 중", "WAITING_VIDEO_APPROVAL": "HITL 4 영상·저장 대기", "SAVING": "저장 중",
    "RECOVERING": "복구 중", "SUCCEEDED": "완료", "REJECTED": "취소됨", "NO_NEW_PRODUCTS": "새 상품 없음",
    "COMPENSATED": "저장 실패 후 정리됨", "FAILED": "실패", "MANUAL_REQUIRED": "수동 확인 필요"}
STOPPED = ("FAILED", "MANUAL_REQUIRED", "COMPENSATED")
STEPS = {"product": "상품 선택", "analysis": "특징·이미지", "script": "대본·비용", "video": "영상 확인"}
RECONCILE = "checkpoint_or_approval_reconciliation_required"
ERRORS = {
    RECONCILE: "승인 기록과 실행 위치가 어긋났습니다. 아래 '안전 대조'로 확인하세요.",
    "collection_validation_or_error": "상품 목록을 읽지 못했습니다. 수집·분석 메뉴에서 랭킹을 다시 가져오세요.",
    "script_validation_or_error": "대본 생성이나 검증에 실패했습니다.",
    "video_submission_uncertain": "영상 요청이 접수됐는지 알 수 없습니다. 제작사 쪽 작업을 확인하기 전에 다시 만들지 마세요.",
    "video_request_outcome_unknown": "영상 요청 결과를 알 수 없습니다. 제작사 쪽 작업을 확인하기 전에 다시 만들지 마세요.",
    "credit_usage_unverified": "실제 사용 크레딧이 확인되지 않아 멈췄습니다.",
    "slack_outcome_unknown": "Slack 알림이 갔는지 알 수 없습니다. 확인 전에 다시 보내지 마세요.",
    "drive_compensation_failed": "저장 실패 뒤 Drive 파일을 정리하지 못했습니다. 아래 남은 항목을 확인하세요.",
    "revision_or_video_limit": "대본 수정 또는 영상 제작 횟수 한도를 넘었습니다.",
    "reselection_limit_or_empty": "상품 다시 고르기 한도를 넘었거나 남은 후보가 없습니다.",
    "analysis_limit": "분석 횟수 한도를 넘었습니다."}
FAULTS = {"none": "없음", "bad_analysis": "잘못된 분석 자료", "video_timeout": "영상 요청 결과 불명확",
          "drive_timeout": "Drive 응답 유실", "sheets_fail": "Sheets 실패 후 정리",
          "compensation_fail": "정리 실패", "slack_unknown": "Slack 결과 불명확"}


def go(page: str, job_id: str | None = None) -> None:
    """버튼 콜백. 메뉴 위젯이 그려지기 전에 값을 바꿔야 한다."""
    st.session_state["page"] = page
    if job_id:
        st.session_state["job"] = job_id


def product_name(snap: dict) -> str:
    return (snap["payload"].get("selected_product") or {}).get("name") or "상품 미정"


def job_label(snap: dict) -> str:
    return f"{product_name(snap)} · {STATUS.get(snap['status'], snap['status'])} · {snap['job_id'][-8:]}"


def pick_job(jobs: list[dict]) -> dict:
    ids = {j["job_id"]: j for j in jobs}
    if st.session_state.get("job") not in ids:
        st.session_state.pop("job", None)
    return ids[st.selectbox("작업", list(ids), key="job", format_func=lambda x: job_label(ids[x]))]


def get_jobs(api: BeautyClient) -> list[dict]:
    jobs = api.call("GET", "/jobs?limit=100")["jobs"]
    if not jobs:
        st.info("아직 작업이 없습니다. 승인·제작 메뉴에서 새 작업을 시작하세요.")
    return jobs


# --- 작업 현황 ------------------------------------------------------------

def home_page(api: BeautyClient) -> None:
    jobs = get_jobs(api)
    if not jobs:
        return
    waiting = [j for j in jobs if j["review"]]
    for column, (label, count) in zip(st.columns(4), {
            "승인 대기": len(waiting), "완료": sum(j["status"] == "SUCCEEDED" for j in jobs),
            "확인 필요": sum(j["status"] in STOPPED for j in jobs), "최근 작업": len(jobs)}.items()):
        column.metric(label, count)
    st.subheader("승인을 기다리는 작업")
    if not waiting:
        st.caption("없음")
    for snap in waiting:
        left, right = st.columns([5, 1])
        left.write(job_label(snap))
        right.button("검토하기", key="open:" + snap["job_id"], on_click=go, args=(REVIEW, snap["job_id"]))
    st.subheader("전체 작업")
    st.dataframe([{"상태": STATUS.get(j["status"], j["status"]), "상품": product_name(j),
                   "대본 버전": j["payload"].get("script_version"), "영상 버전": j["payload"].get("video_version"),
                   "사용 크레딧": used_credits(j["payload"]), "모드": j["mode"], "작업 ID": j["job_id"]}
                  for j in jobs], hide_index=True)
    st.caption("최근 100개까지 보여 줍니다. mock 모드의 크레딧은 가상 값입니다.")


def used_credits(payload: dict) -> int | None:
    known = [v["used_credits"] for v in payload.get("video_history", []) if v.get("used_credits") is not None]
    return sum(known) if known else None


# --- 상품 수집·분석 (A) ---------------------------------------------------

def collect_page() -> None:
    root = root_dir()
    products, warning = collection.read_products(root)
    pid, by_id = collection.pick_product(root, products)
    st.caption("시트는 저장한 뒤 다른 메뉴로 이동하세요. 저장하지 않은 입력은 사라집니다.")
    ranking, sheet, analysis = st.tabs(["1. 랭킹 목록", "2. 상품 시트", "3. 분석 결과"])
    with ranking:
        collection.ranking_tab(root, products, warning)
    with sheet:
        collection.sheet_tab(root, pid) if pid else st.info("먼저 랭킹을 가져오세요.")
    with analysis:
        collection.analysis_tab(root, by_id.get(pid), pid) if pid else st.info("먼저 랭킹을 가져오세요.")


# --- 승인·제작 (HITL 1~4) -------------------------------------------------

def start_mock_job(api: BeautyClient) -> None:
    with st.expander("새 작업 시작"), st.form("mock-job"):
        event = st.text_input("이벤트 ID", "demo-1", help="같은 ID로 다시 보내면 새로 만들지 않고 기존 작업을 돌려줍니다.")
        source = st.selectbox("출처", ["oliveyoung", "coupang"])
        fault = st.selectbox("장애 시험", list(FAULTS), format_func=FAULTS.get)
        st.caption("Mock 상품은 출처마다 한 번만 새 상품으로 잡힙니다. 그 뒤에는 '새 상품 없음'이 정상입니다.")
        if st.form_submit_button("Mock 작업 시작"):
            job = api.call("POST", "/jobs", {"request_id": event.strip(), "source": source, "mode": "mock",
                                             "fault": fault}, trigger=True)
            st.session_state["job"] = job["job_id"]


def show_steps(snap: dict) -> None:
    payload, names = snap["payload"], [*STEPS.values(), "저장·알림"]
    if snap["review"]:
        now = list(STEPS).index(snap["review"]["stage"])
    elif payload.get("final_result"):
        now = len(names)
    else:  # 멈춘 작업은 마지막으로 승인된 단계 다음을 가리킨다
        last = ((payload.get("last_decision") or {}).get("request") or {})
        now = list(STEPS).index(last["stage"]) + (last["action"] == "approve") if last else 0
    for i, (column, name) in enumerate(zip(st.columns(len(names)), names)):
        column.markdown(f"✅ {name}" if i < now else f"**▶ {name}**" if i == now else f":gray[{name}]")
    st.caption(f"상품 다시 고르기 {payload.get('reselect_count', 0)}/{MAX_RESELECT} · "
               f"분석 {payload.get('analysis_count', 0)}/{MAX_ANALYSIS} · "
               f"대본 수정 {payload.get('script_revision_count', 0)}/{MAX_SCRIPT_REVISIONS} · "
               f"영상 {payload.get('video_version', 0)}/{MAX_VIDEOS}")


def review_page(api: BeautyClient, local: bool) -> None:
    root, products, warning = root_dir(), [], ""
    if local:
        products, warning = collection.read_products(root)
        collection.start_job(api, products, warning)
        if warning:
            st.caption(f"새 작업을 시작할 수 없음: {warning}")
    else:
        start_mock_job(api)
    jobs = get_jobs(api)
    if not jobs:
        return
    snap = pick_job(jobs)
    show_steps(snap)
    review, job_id = snap["review"], snap["job_id"]
    if snap["mode"] != "mock":  # 실제 영상 제출은 앞부분 생성을 기다린 뒤 응답한다
        api.http.timeout = httpx.Timeout(2400, connect=2)
    if not review:
        show_result(snap)
    elif review["stage"] == "product":
        collection.product_review(api, root, job_id, review, st.session_state.get("pid"), local=local)
    elif review["stage"] == "analysis":
        collection.analysis_review(api, root, job_id, review, local=local)
    elif review["stage"] == "script":
        script_review(api, snap)
    else:
        video_review(api, snap)


def show_script(script: dict, payload: dict) -> None:
    for column, (label, value) in zip(st.columns(4), {
            "길이": f"{script['duration_seconds']}초", "화면 비율": script["aspect_ratio"],
            "예상 크레딧": script["estimated_credits"], "크레딧 한도": script["credit_limit"]}.items()):
        column.metric(label, value)
    st.caption(f"대본 버전 {script['version']} · 영상 모델 {script.get('provider_model') or '미지정'}")
    st.text(f"타깃: {script['target']}\n첫 문구: {script['hook']}")
    st.write("대본")
    with st.container(border=True):
        st.text(script["script"])
    start, rows = 0, []
    for scene in script["scenes"]:
        rows.append({"시간": f"{start}~{start + scene['seconds']}초", "장면": scene["description"],
                     "영상 프롬프트": scene["video_prompt"]})
        start += scene["seconds"]
    st.write("콘티")
    st.table(rows)
    with st.expander("전체 영상 프롬프트"):
        st.code(script["video_prompt"], language=None, wrap_lines=True)
    used = set(script["used_feature_ids"])
    st.write("대본에 쓴 승인 특징")
    st.dataframe([{"특징 ID": f["feature_id"], "특징": f["claim"], "승인자": f["approved_by"]}
                  for f in payload.get("verified_features", []) if f["feature_id"] in used], hide_index=True)
    image = next((i["image_id"] for i in payload.get("verified_images", [])
                  if i["image_url"] == script.get("reference_image_url")), "확인할 수 없음")
    st.text(f"참조 이미지: {image}\n{script.get('reference_image_url')}")


def decide(api: BeautyClient, snap: dict, approve: str, confirm: str, revise_help: str, limit: bool,
           viewable: bool = True) -> None:
    review, job_id = snap["review"], snap["job_id"]
    key = review["review_id"]
    checked = st.checkbox(confirm, key=f"confirm:{key}")
    if st.button(approve, type="primary", disabled=not (checked and viewable)):
        collection.send(api, job_id, review, action="approve")
    feedback = st.text_area("수정 요청", key=f"revise:{key}", help=revise_help, disabled=limit)
    if limit:
        st.caption("수정 한도에 도달했습니다. 승인하거나 취소만 할 수 있습니다.")
    left, right = st.columns(2)
    if left.button("수정 요청 보내기", disabled=limit or not feedback.strip()):
        collection.send(api, job_id, review, action="revise", feedback=feedback.strip())
    if right.button("작업 취소"):
        collection.send(api, job_id, review, action="cancel")


def script_review(api: BeautyClient, snap: dict) -> None:
    st.subheader("HITL 3 · 대본·프롬프트·비용 승인")
    payload, script = snap["payload"], snap["review"]["target"]
    if payload.get("feedback"):
        st.info(f"반영을 요청한 내용: {payload['feedback']}")
    show_script(script, payload)
    if snap["mode"] == "mock":
        st.info("이 서버의 대본과 영상은 Mock입니다. 승인해도 비용이 발생하지 않습니다.")
    else:
        st.warning(f"승인하면 바로 영상을 만들며 약 {script['estimated_credits']} 크레딧을 씁니다. "
                   "영상을 버려도 환급되지 않을 수 있고, 처리에 수십 분이 걸릴 수 있습니다.")
    decide(api, snap, "대본 승인·영상 제작", "대본, 프롬프트, 비용을 확인했습니다.",
           "대본을 새로 만들고 다시 HITL 3 승인을 받습니다.",
           payload.get("script_revision_count", 0) >= MAX_SCRIPT_REVISIONS)


def download(api: BeautyClient, path: str) -> httpx.Response:
    return api.http.get(api.base + path, headers={"Authorization": "Bearer " + api.approver})


def video_review(api: BeautyClient, snap: dict) -> None:
    st.subheader("HITL 4 · 최종 영상·저장 승인")
    payload, target = snap["payload"], snap["review"]["target"]
    video = target["video"]
    left, right = st.columns([2, 3])
    viewable = True
    with left:
        if (video.get("artifact_ref") or "").startswith("mock:"):
            st.info("Mock 영상이라 재생할 파일이 없습니다.")
        else:
            got = download(api, f"/jobs/{snap['job_id']}/review/video")
            if got.status_code == 200:
                st.video(got.content)
            else:
                viewable = False
                st.error("검증된 영상을 불러오지 못해 승인할 수 없습니다.")
    with right:
        st.metric("이 영상의 사용 크레딧", video.get("used_credits"))
        st.caption(f"영상 버전 {video['video_version']} · 크레딧 기준: {payload.get('credit_usage_basis', '미확인')}")
        if not (video.get("artifact_ref") or "").startswith("mock:"):
            quality = download(api, f"/jobs/{snap['job_id']}/review/quality")
            if quality.status_code == 200:
                report = quality.json()
                warnings = report.get("warnings") or []
                if warnings:
                    st.warning("자동 검사에서 볼 곳\n" + "".join(f"\n- {w}" for w in warnings))
                else:
                    st.success("자동 검사 경고 없음. 얼굴·제품·문구는 직접 확인하세요.")
                with st.expander("자동 검사 전체"):
                    st.json(report)
            else:
                st.caption("자동 검사 보고서 없음")
        st.write("승인하면 저장할 곳")
        st.table([{"서비스": k, "대상": str(v)} for k, v in target["storage_plan"].items()])
    with st.expander("승인한 대본"):
        show_script(payload["script"], payload)
    decide(api, snap, "영상 승인·저장", "영상과 저장할 곳을 확인했습니다.",
           "대본부터 다시 만들고 HITL 3 승인을 받습니다. 새 영상에는 크레딧이 또 듭니다.",
           payload.get("script_revision_count", 0) >= MAX_SCRIPT_REVISIONS
           or payload.get("video_version", 0) >= MAX_VIDEOS, viewable)


def show_result(snap: dict) -> None:
    payload, status = snap["payload"], snap["status"]
    st.subheader(f"결과 · {STATUS.get(status, status)}")
    if status in STOPPED:
        error = payload.get("error") or ""
        st.error(ERRORS.get(error) or f"작업이 멈췄습니다. {error}")
        st.button("로그 보기", on_click=go, args=(LOGS, snap["job_id"]))
    elif status == "NO_NEW_PRODUCTS":
        st.info("모든 상품이 이전 작업에 이미 등록되어 있습니다. 정상 종료입니다.")
    if result := payload.get("final_result"):
        if snap["mode"] == "mock":
            st.info("Mock 결과입니다. 실제 Drive·Sheets·Slack에는 아무것도 저장하지 않았습니다.")
        else:
            st.link_button("Drive에서 영상 열기", result["drive_url"])
        st.table([{"항목": k, "값": str(result[v])} for k, v in {
            "상품 ID": "product_id", "대본 버전": "script_version", "영상 버전": "video_version",
            "Drive 파일": "drive_file_id", "Sheets 행": "sheet_row_key", "Slack 메시지": "slack_message_id",
            "사용 크레딧": "used_credits"}.items()])
    if history := payload.get("video_history"):
        st.write("영상 제작 이력")
        st.dataframe([{"영상 버전": v["video_version"], "상태": v["status"], "사용 크레딧": v["used_credits"],
                       "제작사 작업 ID": v["provider_task_id"]} for v in history], hide_index=True)
    if payload.get("script"):
        with st.expander("마지막 대본"):
            show_script(payload["script"], payload)


# --- 실행 로그·오류 -------------------------------------------------------

def logs_page(api: BeautyClient) -> None:
    jobs = get_jobs(api)
    if not jobs:
        return
    snap = pick_job(jobs)
    payload, job_id = snap["payload"], snap["job_id"]
    if snap["status"] in STOPPED:
        error = payload.get("error") or ""
        st.error(ERRORS.get(error) or f"{STATUS[snap['status']]} {error}")
        if payload.get("recovery"):
            st.write("정리하지 못하고 남은 항목")
            st.json(payload["recovery"])
        if error == RECONCILE:
            st.caption("기록이 정확히 맞을 때만 이어서 진행합니다. 기록된 승인이 이때 실행될 수 있습니다.")
            if st.button("안전 대조"):
                with st.spinner("대조 중"):
                    api.call("POST", f"/jobs/{job_id}/reconcile")
                st.rerun()
    events = api.call("GET", f"/jobs/{job_id}/events")
    st.subheader("외부 작업")
    if events["operations"]:
        st.dataframe([{"종류": o["kind"], "상태": o["status"], "작업 ID": o["operation_id"]}
                      for o in events["operations"]], hide_index=True)
    else:
        st.caption("없음")
    st.subheader("실행 기록")
    st.dataframe([{"시각": f"{datetime.fromisoformat(e['occurred_at']).astimezone(KST):%m-%d %H:%M:%S}", "단계": e["event_type"], "결과": e["outcome"],
                   "내용": ", ".join(f"{k}={v}" for k, v in e["payload"].items())}
                  for e in events["audit_events"]], hide_index=True)
    with st.expander("작업 원본 데이터"):
        st.json(snap)


# --- 화면 틀 --------------------------------------------------------------

def main() -> None:
    st.set_page_config(page_title="TeamF Beauty AX", layout="wide")
    for key in ("pid", "job"):  # 다른 메뉴로 가도 고른 상품과 작업을 기억한다
        if key in st.session_state:
            st.session_state[key] = st.session_state[key]
    with st.sidebar:
        st.title("TeamF Beauty AX")
        page = st.radio("메뉴", PAGES, key="page")
        server = st.radio("연결 서버", list(SERVERS), key="server",
                          help="실제 수집·분석 서버도 대본·영상·저장은 Mock입니다.")
        st.button("새로고침")
    st.title(page)
    if message := st.session_state.pop("flash", ""):
        st.success(message)
    if page == COLLECT:
        collect_page()
        return
    variable, default, module = SERVERS[server]
    base = os.environ.get(variable) or default
    trigger, approver = (os.environ.get(k, "") for k in ("LOCAL_TRIGGER_TOKEN", "LOCAL_APPROVER_TOKEN"))
    if not trigger or not approver:
        st.info("작업을 보려면 .env의 토큰이 필요합니다. docs/ui.md대로 다시 실행하세요.")
        return
    api = BeautyClient(base, trigger, approver)
    api.http.timeout = httpx.Timeout(180, connect=2)  # 승인 응답은 다음 단계가 끝난 뒤에 온다
    try:
        if page == HOME:
            home_page(api)
        elif page == REVIEW:
            review_page(api, server == REAL)
        else:
            logs_page(api)
    except httpx.HTTPStatusError as exc:
        try:
            detail = exc.response.json().get("detail")
        except ValueError:
            detail = ""
        st.error(f"서버가 거절함({exc.response.status_code}): {detail or '사유 없음'}")
    except (httpx.ConnectError, httpx.ConnectTimeout):
        st.info(f"서버({base})가 꺼져 있습니다. 다른 터미널에서 실행하세요.")
        st.code(f"uv run --locked --env-file .env python -m {module}", language="powershell")
    except httpx.HTTPError:
        st.error("응답을 받지 못했습니다. 처리됐을 수 있으니 새로고침해 상태를 먼저 확인하세요.")
    finally:
        api.close()


if __name__ == "__main__":
    main()
