"""실행: uv run --locked --group ui streamlit run ui/orchestration_app.py"""
import os
import sys
from pathlib import Path
from uuid import uuid4
import httpx
import streamlit as st
# console entrypoint로 실행해도 저장소의 app 패키지를 찾는다.
root=str(Path(__file__).resolve().parents[1])
if root not in sys.path: sys.path.insert(0,root)
from app.api.client import BeautyClient
from app.shared.contracts import content_hash

st.set_page_config(page_title="Beauty AX 승인",layout="wide")
st.title("Beauty AX · 작업 및 승인")
st.caption("4단계 승인 · 기본 API는 Mock · 실제 영상과 외부 저장은 별도 통합·승인 필요")
with st.sidebar:
    st.write("서버 연결")
    st.code(os.environ.get("API_BASE_URL","http://127.0.0.1:8000"))
    trigger=st.text_input("작업 생성 토큰",value=os.environ.get("LOCAL_TRIGGER_TOKEN",""),type="password")
    approver=st.text_input("검토자 토큰",value=os.environ.get("LOCAL_APPROVER_TOKEN",""),type="password")
    st.button("상태 새로고침")

if not approver:
    st.info("검토자 토큰을 입력하면 작업 목록을 조회합니다.")
    st.stop()
api=BeautyClient(os.environ.get("API_BASE_URL","http://127.0.0.1:8000"),trigger,approver)


def pending_id(body):
    # 응답 유실 후 같은 버튼을 눌러도 같은 논리 요청 ID를 유지한다.
    key=content_hash(body)
    ids=st.session_state.setdefault("request_ids",{})
    if key not in ids: ids[key]="ui-"+uuid4().hex
    return ids[key]


def remember_response(response):
    if response.get("task_id"):
        st.session_state["pending_task"] = response["task_id"]
    elif response.get("job_id"):
        st.session_state["active_job"] = response["job_id"]


try:
    health=api.call("GET","/health")
    mode=health.get("mode","mock")
    publication_enabled=health.get("publication_enabled",True)
    if mode=="integration":
        st.warning("실제 통합 모드: HITL2 이후 대본 비용, HITL3 이후 영상 비용이 발생할 수 있습니다.")
        st.caption("외부 게시: "+("설정됨 · HITL4 승인 필요" if publication_enabled else "비활성화 · 영상 시험 전용"))
    pending=st.session_state.get("pending_task")
    if pending:
        response=api.http.get(api.base+"/tasks/"+pending,headers={"Authorization":"Bearer "+approver})
        if response.status_code==404:
            st.error("티켓을 찾을 수 없습니다. 서버가 재시작됐을 수 있습니다. 새 생성 요청을 보내지 말고 원장을 확인하세요.")
            if st.button("티켓 표시 해제 · 작업 원장 확인"):
                st.session_state.pop("pending_task",None)
                st.rerun()
            st.stop()
        response.raise_for_status()
        ticket=response.json()
        if ticket["status"]=="RUNNING":
            st.info("서버 작업 처리 중입니다. 이 화면을 새로고침해 상태를 확인하세요. 중복 생성하지 마세요.")
            st.code(pending)
            st.stop()
        st.session_state.pop("pending_task",None)
        if ticket["status"]=="ERROR":
            st.error("작업 응답 오류: "+str(ticket["error"])+" · 현재 작업 상태와 감사 로그를 먼저 확인하세요.")
        else:
            remember_response(ticket["result"])
    if health.get("busy"):
        st.info("다른 요청을 처리 중입니다. 완료 후 상태 새로고침을 눌러주세요.")
        st.stop()
    with st.expander("새 Mock 작업" if mode=="mock" else "새 실제 통합 작업",expanded=False):
        with st.form("create_job"):
            source=st.selectbox("출처",["oliveyoung","coupang"] if mode=="mock" else ["oliveyoung"])
            url=st.text_input("랭킹 URL",value="https://example.com/mock-ranking" if mode=="mock" else
                             "https://www.oliveyoung.co.kr/store/main/getBestList.do")
            limit=st.number_input("수집 상한",min_value=1,max_value=100,value=20)
            st.session_state.setdefault("event_id","manual-"+uuid4().hex)
            event_id=st.text_input("이벤트 ID · 동일 ID는 동일 작업",key="event_id")
            create=st.form_submit_button("Mock 작업 생성" if mode=="mock" else "실제 작업 시작",disabled=not trigger)
        if create:
            created=api.call("POST","/jobs",{"request_id":event_id,"source":source,"source_url":url,"limit":limit,"mode":mode},trigger=True)
            remember_response(created)
            if created.get("task_id"): st.rerun()
            st.success("작업 접수: "+created["status"])
    jobs=api.call("GET","/jobs?limit=100")["jobs"]
    if not jobs:
        st.info("작업이 없습니다. 새 Mock 작업을 생성하세요.")
        st.stop()
    st.dataframe([{"작업":s["job_id"],"모드":s["mode"],"상태":s["status"],
                   "검토":(s.get("review") or {}).get("stage","")} for s in jobs],hide_index=True)
    ids=[s["job_id"] for s in jobs]
    active=st.session_state.get("active_job",ids[0])
    job_id=st.selectbox("검토할 작업",ids,index=ids.index(active) if active in ids else 0)
    snap=api.call("GET",f"/jobs/{job_id}")
    st.write(f"현재 상태: **{snap['status']}** · 모드: {snap['mode']}")
    payload=snap["payload"]
    review=snap.get("review")
    if review:
        stage=review["stage"]
        st.subheader({"product":"HITL1 · 상품 선택","analysis":"HITL2 · 특징·이미지 검토",
                      "script":"HITL3 · 대본·프롬프트·비용","video":"HITL4 · 최종 영상·저장"}[stage])
        st.caption("검토 ID: "+review["review_id"])
        with st.expander("승인 대상 원본·근거",expanded=True): st.json(review["target"])
        if stage=="video":
            video=payload.get("video_result") or {}
            if str(video.get("artifact_ref","")).startswith("mock:"):
                st.info("Mock 영상입니다. 실제 MP4 파일은 생성하지 않습니다.")
            else:
                response=api.http.get(api.base+f"/jobs/{job_id}/review/video",headers={"Authorization":"Bearer "+approver})
                if response.status_code==200: st.video(response.content)
                else: st.warning("검증된 영상 미리보기를 제공할 수 없습니다.")
                quality=api.http.get(api.base+f"/jobs/{job_id}/review/quality",headers={"Authorization":"Bearer "+approver})
                if quality.status_code==200:
                    with st.expander("자동 품질 검사 · 최종 판단은 사람"): st.json(quality.json())
        with st.form("review-"+review["review_id"]):
            actions={"product":["approve","reselect","cancel"],"analysis":["approve","reanalyze","reselect","cancel"],
                     "script":["approve","revise","cancel"],"video":["approve","revise","cancel"]}[stage]
            action=st.selectbox("처리",actions)
            product_id=None
            features=[]
            images=[]
            if stage=="product":
                products=payload.get("products",[])
                names={p["product_id"]:p["name"] for p in products}
                product_id=st.selectbox("상품",list(names),format_func=lambda x:f"{names[x]} · {x}")
            elif stage=="analysis":
                analysis=payload.get("analysis") or {}
                product_id=(payload.get("selected_product") or {}).get("product_id")
                fs={f["feature_id"]:f for f in analysis.get("features",[])}
                imgs={i["image_id"]:i for i in analysis.get("detail",{}).get("images",[])}
                features=st.multiselect("광고에 사용할 특징",list(fs),format_func=lambda x:fs[x]["claim"])
                images=st.multiselect("사용할 이미지 · 첫 번째가 대표",list(imgs))
                for iid in images: st.image(str(imgs[iid]["image_url"]),caption=iid,width=240)
                if not analysis: st.warning("분석 자료가 불완전합니다. 재분석·상품 변경·취소를 선택하세요.")
            feedback=st.text_area("수정·재분석 사유")
            submit=st.form_submit_button("검토 결과 제출")
        if submit:
            if stage=="video" and action=="approve" and not publication_enabled:
                st.warning("외부 게시가 비활성화된 영상 시험 서버입니다. 게시 승인을 전송하지 않습니다.")
                st.stop()
            body={k:review[k] for k in ("review_id","stage","target_hash")}|{"action":action}
            if stage=="product" and action in ("approve","reselect"): body["product_id"]=product_id
            if stage=="analysis" and action=="approve": body|={"product_id":product_id,"feature_ids":features,"image_ids":images}
            if action in ("revise","reanalyze"):
                if not feedback.strip(): st.warning("수정·재분석 사유를 입력하세요."); st.stop()
                body["feedback"]=feedback
            body["request_id"]=pending_id(body)
            remember_response(api.call("POST",f"/jobs/{job_id}/review",body))
            st.rerun()
    if payload.get("final_result"):
        st.subheader("최종 결과")
        result=payload["final_result"]
        st.json(result)
        st.link_button("Drive 결과 열기",result["drive_url"])
    if payload.get("video_history"):
        st.write("영상 제작·크레딧 이력 · 환급 여부와 별개")
        st.caption("기록 기준: "+payload.get("credit_usage_basis","mock" if snap["mode"]=="mock" else "unverified"))
        st.dataframe(payload["video_history"],hide_index=True)
    if snap["status"] in ("FAILED","MANUAL_REQUIRED","COMPENSATED"):
        st.warning(payload.get("error") or snap["status"])
        if payload.get("error") in ("missing_credit_usage","credit_usage_unverified"):
            st.info("영상 생성은 완료됐지만 비용 검증은 미완료입니다. 아래 재생은 HITL4 승인이나 게시를 의미하지 않습니다.")
            response=api.http.get(api.base+f"/jobs/{job_id}/cost-pending/video",headers={"Authorization":"Bearer "+approver})
            if response.status_code==200: st.video(response.content)
        if payload.get("recovery"): st.json(payload["recovery"])
        if st.button("승인 원장·체크포인트 안전 대조"):
            remember_response(api.call("POST",f"/jobs/{job_id}/reconcile"))
            st.rerun()
    with st.expander("감사 로그·외부 작업 장부"):
        st.json(api.call("GET",f"/jobs/{job_id}/events"))
except httpx.HTTPStatusError as exc:
    st.error(f"API 오류 {exc.response.status_code}: "+str(exc.response.json().get("detail","요청 실패")))
except httpx.HTTPError:
    st.error("서버 응답을 확인하지 못했습니다. 같은 요청 ID를 유지합니다. 서버 상태를 먼저 확인하세요.")
finally:
    api.close()
