"""실행 가능한 LangGraph v0.3 Mock. 외부 쓰기는 Mock adapter만 사용.
승인 노드는 interrupt만 수행, 모든 부수 효과는 별도 노드.
"""
from datetime import datetime, timezone
import time
from langgraph.graph import StateGraph, START, END
from langgraph.types import interrupt
from app.shared.schemas import (Product, Candidate, VerifiedFeature, VerifiedImage,
    AdScript, ApprovalRecord, ReviewRequest, ApprovedScript, VideoRequest, VideoResult, FinalResult)
from app.shared.contracts import (content_hash, candidate_hash, verify_analysis_selection,
    validate_script_features, validate_script_images, validate_approved_script, video_operation_id)
from .state import WorkflowState
from app.integrations.errors import ConfirmedNoWrite

MAX_RESELECT=3
MAX_ANALYSIS=3
MAX_SCRIPT_REVISIONS=3
MAX_VIDEOS=2
MAX_POLLS=3  # Mock 전용. 실제 provider는 간격·deadline·재조회 정책이 별도 필요.

def model(value): return value.model_dump(mode="json")
def stop(status, error=None):
    return {"status":status,"review":None,"error":error or ""}
def make_review(s,stage,target,status,**extra):
    seq=s.get("review_seq",0)+1
    digest=candidate_hash([Candidate.model_validate(target)]) if stage=="analysis" else content_hash(target)
    return {"review_seq":seq,"review":{"review_id":f"{s['job_id']}:{stage}:{seq}",
            "stage":stage,"target_hash":digest,"target":target},"status":status,"decision":None,**extra}
def decision(s):
    data=s["decision"]
    return ReviewRequest.model_validate(data["request"]),ApprovalRecord.model_validate(data["record"])
def waiting(state):
    value=interrupt(state["review"])
    return {"decision":value,"last_decision":value,"review":None}

def route_action(s): return s["decision"]["request"]["action"]
def finished(s): return s["status"] in {"FAILED","MANUAL_REQUIRED","NO_NEW_PRODUCTS","REJECTED","COMPENSATED","SUCCEEDED"}

def storage_plan_for(publication):
    return (publication.storage_plan() if hasattr(publication,"storage_plan") else
            {"drive":"configured-test-folder","sheets":"configured-test-sheet","slack":"configured-test-channel"})

def build_graph(store, collection, creative, video, publication, checkpointer, *, mode="mock",
                poll_interval=0, poll_deadline=600, usage_basis="mock"):
    storage_plan=storage_plan_for(publication)
    verified_status="VERIFIED_MOCK" if mode=="mock" else "VERIFIED_EXTERNAL"
    def event(s, action, outcome, details=None):
        store.audit(s["job_id"],action,outcome,details or {})

    def collect(s):
        try:
            args=s["input"]
            items=[Product.model_validate(model(x) if hasattr(x,"model_dump") else x)
                   for x in collection.collect_products(args["source"],args["source_url"],args["limit"])]
            if any(x.source!=args["source"] for x in items): raise ValueError("수집 출처 불일치")
            if len(items)>args["limit"]: raise ValueError("수집 한도 초과")
            new=store.claim_products(s["job_id"],items)
            new.sort(key=lambda p:(p["rank"],p["product_id"]))
            event(s,"COLLECT","MOCK_OK",{"collected":len(items),"new":len(new)})
            if not new: return stop("NO_NEW_PRODUCTS")
            return {"products":new,"status":"FILTERING"}
        except Exception as exc:
            event(s,"COLLECT","FAILED",{"type":type(exc).__name__})
            return stop("FAILED","collection_validation_or_error")

    def product_review(s):
        return make_review(s,"product",s["products"],"WAITING_SELECTION",
                      selected_product=None,analysis=None,verified_features=[],verified_images=[],
                      script=None,approved_script=None,video_result=None,feedback="",analysis_count=0)

    def reselect(s):
        req,_=decision(s)
        count=s.get("reselect_count",0)+1
        products=[p for p in s["products"] if p["product_id"]!=req.product_id]
        if count>MAX_RESELECT or not products: return stop("MANUAL_REQUIRED","reselection_limit_or_empty")
        return {"reselect_count":count,"products":products}
    def select_product(s):
        req,_=decision(s)
        selected=next(p for p in s["products"] if p["product_id"]==req.product_id)
        event(s,"PRODUCT_SELECTED","APPROVED",{"product_id":req.product_id})
        return {"selected_product":selected,"analysis_count":0,"feedback":""}

    def analyze(s):
        count=s.get("analysis_count",0)+1
        if count>MAX_ANALYSIS: return stop("MANUAL_REQUIRED","analysis_limit")
        try:
            product=Product.model_validate(s["selected_product"])
            candidate=Candidate.model_validate(model(collection.analyze_product(product,feedback=s.get("feedback",""))))
            if candidate.detail.product.source!=product.source or candidate.detail.product.product_id!=product.product_id:
                raise ValueError("선택 상품 불일치")
            if s["input"]["fault"]=="bad_analysis": raise ValueError("injected_bad_analysis")
            if candidate.detail.product != product: raise ValueError("선택 상품 메타데이터 변경")
            if not candidate.detail.images or any(not i.evidence_ids for i in candidate.detail.images):
                event(s,"ANALYZE","REVIEW_REQUIRED",{"attempt":count})
                return make_review(s,"analysis",model(candidate),"WAITING_ANALYSIS",analysis=model(candidate),
                                   analysis_count=count,error="analysis_images_need_human_review")
            event(s,"ANALYZE","MOCK_OK",{"attempt":count})
            return make_review(s,"analysis",model(candidate),"WAITING_ANALYSIS",analysis=model(candidate),analysis_count=count)
        except Exception as exc:
            event(s,"ANALYZE","FAILED",{"type":type(exc).__name__})
            if s["input"]["fault"]=="bad_analysis":
                return stop("FAILED","analysis_validation_or_error") | {"analysis_count":count}
            # 형식이 불완전한 분석도 사람이 재분석/상품 변경/취소를 선택할 수 있다.
            target={"product":s["selected_product"],"analysis_unavailable":True,"error_code":type(exc).__name__}
            seq=s.get("review_seq",0)+1
            return {"status":"WAITING_ANALYSIS","analysis":None,"analysis_count":count,"decision":None,
                    "error":"analysis_requires_reanalysis","review_seq":seq,
                    "review":{"review_id":f"{s['job_id']}:analysis:{seq}","stage":"analysis",
                              "target_hash":content_hash(target),"target":target}}
    def feedback(s):
        req,_=decision(s)
        return {"feedback":req.feedback or ""}
    def verified(s):
        req,record=decision(s)
        fs,imgs=verify_analysis_selection([Candidate.model_validate(s["analysis"])],req,record)
        event(s,"VERIFY_FEATURES","APPROVED",{"features":req.feature_ids,"images":req.image_ids})
        return {"verified_features":[model(x) for x in fs],"verified_images":[model(x) for x in imgs],"feedback":""}

    def plan(s):
        version=s.get("script_version",0)+1
        try:
            product=Product.model_validate(s["selected_product"])
            fs=[VerifiedFeature.model_validate(x) for x in s["verified_features"]]
            imgs=[VerifiedImage.model_validate(x) for x in s["verified_images"]]
            previous=AdScript.model_validate(s["script"]) if s.get("script") else None
            script=AdScript.model_validate(model(creative.generate_script(product,fs,verified_images=imgs,version=version,
                                                              feedback=s.get("feedback",""),previous=previous)))
            if (script.product_id,script.version)!=(product.product_id,version):
                raise ValueError("대본 상품 또는 버전 불일치")
            validate_script_features(script,fs)
            validate_script_images(script,imgs)
            if script.reference_image_url is None: raise ValueError("승인된 참조 이미지 필요")
            event(s,"PLAN","MOCK_OK",{"version":version,"credit_limit":script.credit_limit})
            return make_review(s,"script",model(script),"WAITING_SCRIPT_APPROVAL",script=model(script),
                              script_version=version,approved_script=None,video_result=None)
        except Exception as exc:
            event(s,"PLAN","FAILED",{"type":type(exc).__name__})
            return stop("FAILED","script_validation_or_error")

    def revise(s):
        req,_=decision(s)
        count=s.get("script_revision_count",0)+1
        if count>MAX_SCRIPT_REVISIONS or (req.stage=="video" and s.get("video_version",0)>=MAX_VIDEOS):
            return stop("MANUAL_REQUIRED","revision_or_video_limit")
        event(s,"REVISION","REQUESTED",{"stage":req.stage,"script_version":s["script_version"]})
        return {"script_revision_count":count,"feedback":req.feedback or "","approved_script":None}
    def approve_script(s):
        _,record=decision(s)
        script=AdScript.model_validate(s["script"])
        approved=ApprovedScript(script=script,approval=record)
        validate_approved_script(approved,s["job_id"])
        version=s.get("video_version",0)+1
        if version>MAX_VIDEOS: return stop("MANUAL_REQUIRED","video_limit")
        request=VideoRequest(job_id=s["job_id"],operation_id=video_operation_id(s["job_id"],version),
            video_version=version,approved_script=approved,reference_image_url=script.reference_image_url,
            verified_features=[VerifiedFeature.model_validate(x) for x in s["verified_features"]],
            verified_images=[VerifiedImage.model_validate(x) for x in s["verified_images"]])
        return {"approved_script":model(approved),"video_request":model(request),"video_version":version,
                "status":"VIDEO_SUBMITTING","poll_count":0,"poll_started_at":time.time()}

    def valid_video(result,req):
        result=VideoResult.model_validate(model(result))
        if result.operation_id!=req.operation_id or result.video_version!=req.video_version:
            raise ValueError("영상 작업 식별자 불일치")
        if result.used_credits is not None and result.used_credits>req.approved_script.script.credit_limit:
            raise ValueError("승인 비용 초과")
        return result
    def submit_video(s):
        req=VideoRequest.model_validate(s["video_request"])
        validate_approved_script(req.approved_script,s["job_id"])
        old=store.operation(req.operation_id)
        if old and old["status"]=="REQUESTED":
            return stop("MANUAL_REQUIRED","video_request_outcome_unknown")
        try:
            if old:
                result=valid_video(VideoResult.model_validate(old["payload"]),req)
            else:
                if not store.claim_operation(req.operation_id,s["job_id"],"video",{"request":model(req)}):
                    return stop("MANUAL_REQUIRED","video_claim_conflict")
                if s["input"]["fault"]=="video_timeout": raise TimeoutError("injected")
                result=valid_video(video.submit_video(req),req)
                store.record_operation(req.operation_id,s["job_id"],"video",result.status,model(result))
            event(s,"VIDEO_SUBMIT",result.status,{"operation_id":req.operation_id,"provider_task_id":result.provider_task_id})
            return {"video_result":model(result),"status":"VIDEO_PROCESSING"}
        except Exception as exc:
            event(s,"VIDEO_SUBMIT","UNKNOWN",{"operation_id":req.operation_id,"type":type(exc).__name__})
            return stop("MANUAL_REQUIRED","video_submission_uncertain")
    def poll_video(s):
        req=VideoRequest.model_validate(s["video_request"])
        count=s.get("poll_count",0)+1
        try:
            old=store.operation(req.operation_id)
            result=VideoResult.model_validate(old["payload"])
            if result.status=="PROCESSING":
                if count>MAX_POLLS: return stop("MANUAL_REQUIRED","video_poll_limit")
                if time.time()-s.get("poll_started_at",time.time())>=poll_deadline:
                    return stop("MANUAL_REQUIRED","video_poll_deadline")
                if poll_interval: time.sleep(min(poll_interval,10))
                result=valid_video(video.get_video_status(req.operation_id,result.provider_task_id,req.video_version),req)
                if result.provider_task_id!=s["video_result"].get("provider_task_id"):
                    raise ValueError("조회한 외부 영상 ID가 변경됨")
                store.record_operation(req.operation_id,s["job_id"],"video",result.status,model(result))
            event(s,"VIDEO_POLL",result.status,{"provider_task_id":result.provider_task_id,"poll_count":count,
                                                "used_credits":result.used_credits})
            update={"video_result":model(result),"poll_count":count,"credit_usage_basis":usage_basis}
            if result.status=="PROCESSING": return update
            if result.status!="COMPLETED":
                return update | stop("FAILED" if result.status=="FAILED" else "MANUAL_REQUIRED","video_"+result.status.lower())
            if result.used_credits is None: return update | stop("MANUAL_REQUIRED","missing_credit_usage")
            history=[v for v in s.get("video_history",[]) if v["operation_id"]!=result.operation_id]+[model(result)]
            if mode!="mock" and usage_basis!="provider_verified":
                return update | {"video_history":history} | stop("MANUAL_REQUIRED","credit_usage_unverified")
            target={"video":model(result),"storage_plan":storage_plan}
            return make_review(s,"video",target,"WAITING_VIDEO_APPROVAL",video_history=history,**update)
        except Exception as exc:
            event(s,"VIDEO_POLL","UNKNOWN",{"type":type(exc).__name__})
            return stop("MANUAL_REQUIRED","video_poll_uncertain")

    def reject(s):
        event(s,"REJECT","REJECTED",{"video_history":s.get("video_history",[]),"final_publish":False})
        return stop("REJECTED")
    def check_publish(s):
        req,record=decision(s)
        # 마지막 검토 snapshot은 exact video + storage plan에 묶인다.
        if record.stage!="video" or req.action!="approve": raise ValueError("HITL4 승인 필요")
        video_result=VideoResult.model_validate(s["video_result"])
        target={"video":model(video_result),"storage_plan":storage_plan}
        if record.target_hash!=content_hash(target): raise ValueError("영상 또는 저장 계획 변경")
        return {"status":"SAVING","publication":{}}

    def opid(s,kind): return f"{s['job_id']}:{kind}:{s['video_version']}"
    def publish_step(s,kind):
        oid=opid(s,kind)
        fault=s["input"]["fault"]
        try:
            previous=store.operation(oid)
            verify={"drive":publication.verify_drive,"sheets":publication.verify_sheet,"slack":publication.verify_slack}[kind]
            existing=verify(oid)
            if previous and not existing and previous["status"] in ("REQUESTED","UNKNOWN"):
                return stop("MANUAL_REQUIRED",f"{kind}_outcome_unknown") | {"error":f"{kind}_outcome_unknown"}
            if previous and previous["status"].startswith("COMPENSATED"):
                return stop("MANUAL_REQUIRED",f"{kind}_already_compensated")
            if existing:
                result=existing
            else:
                if not store.claim_operation(oid,s["job_id"],kind,{}):
                    return stop("MANUAL_REQUIRED",f"{kind}_claim_conflict")
                if kind=="sheets" and fault in ("sheets_fail","compensation_fail"):
                    store.record_operation(oid,s["job_id"],kind,"FAILED",{"error":"injected_confirmed_no_write"})
                    event(s,"EXTERNAL_WRITE","FAILED",{"kind":kind,"operation_id":oid})
                    return {"error":"confirmed_sheets_failure","status":"RECOVERING"}
                if kind=="slack" and fault=="slack_unknown":
                    store.record_operation(oid,s["job_id"],kind,"UNKNOWN",{})
                    event(s,"EXTERNAL_WRITE","UNKNOWN",{"kind":kind,"operation_id":oid})
                    return stop("MANUAL_REQUIRED","slack_outcome_unknown")
                if kind=="drive":
                    result=publication.upload_drive(oid,VideoResult.model_validate(s["video_result"]))
                elif kind=="sheets":
                    result=publication.write_sheet(oid,{"job_id":s["job_id"],"product_id":s["selected_product"]["product_id"],
                                                             "drive_file_id":s["publication"]["drive"]["file_id"]})
                else:
                    result=publication.notify_slack(oid,{"job_id":s["job_id"],"sheet_row_key":s["publication"]["sheets"]["row_key"]})
            # drive_timeout은 응답 유실 시 read-back으로 기존 결과 확인.
            if kind=="drive" and fault=="drive_timeout": event(s,"DRIVE_RESPONSE_LOST","TIMEOUT",{"operation_id":oid})
            actual=verify(oid)
            expected_ok=bool(actual)
            if actual:
                if kind=="drive": expected_ok=actual.get("video_sha256")==s["video_result"]["video_sha256"] and bool(actual.get("file_id"))
                elif kind=="sheets": expected_ok=(actual.get("job_id")==s["job_id"] and
                     actual.get("product_id")==s["selected_product"]["product_id"] and
                     actual.get("drive_file_id")==s["publication"]["drive"]["file_id"])
                else: expected_ok=(actual.get("job_id")==s["job_id"] and actual.get("sheet_row_key")==s["publication"]["sheets"]["row_key"])
            if not expected_ok or actual!=result:
                store.record_operation(oid,s["job_id"],kind,"UNKNOWN",{})
                return stop("MANUAL_REQUIRED",f"{kind}_verification_uncertain")
            store.record_operation(oid,s["job_id"],kind,verified_status,actual)
            event(s,"EXTERNAL_WRITE",verified_status,{"kind":kind,"operation_id":oid,"external_id":actual.get("file_id") or actual.get("row_key") or actual.get("message_id")})
            return {"publication":s.get("publication",{})|{kind:actual},"status":"SAVING"}
        except ConfirmedNoWrite:
            store.record_operation(oid,s["job_id"],kind,"FAILED",{"error":"confirmed_no_write"})
            event(s,"EXTERNAL_WRITE","FAILED",{"kind":kind,"operation_id":oid})
            return {"error":f"confirmed_{kind}_failure","status":"RECOVERING"}
        except Exception as exc:
            event(s,"EXTERNAL_WRITE","UNKNOWN",{"kind":kind,"type":type(exc).__name__})
            return stop("MANUAL_REQUIRED",f"{kind}_outcome_unknown")

    def recover(s):
        failed=next((k for k in ("drive","sheets","slack") if s.get("error")==f"confirmed_{k}_failure"),None)
        if not failed: return stop("MANUAL_REQUIRED","unsafe_compensation")
        verifies={"drive":publication.verify_drive,"sheets":publication.verify_sheet,"slack":publication.verify_slack}
        confirmed=s.get("publication",{})
        remaining=[]
        compensated=set()
        try:
            for kind in ("drive","sheets","slack"):
                actual=verifies[kind](opid(s,kind))
                if actual!=confirmed.get(kind): return stop("MANUAL_REQUIRED","unexpected_external_changes")
            for kind in reversed(("drive","sheets","slack")):
                if kind not in confirmed: continue
                oid=opid(s,kind)
                try:
                    if s["input"]["fault"]=="compensation_fail": raise RuntimeError("injected")
                    # 보상도 별도 claim: 응답 유실 후 무조건 재삭제하지 않는다.
                    if not store.claim_operation(oid+":compensate",s["job_id"],"compensate_"+kind,{"target":confirmed[kind]}):
                        raise RuntimeError("compensation_claim_exists")
                    if not publication.compensate(oid) or verifies[kind](oid) is not None:
                        raise RuntimeError("compensation_not_verified")
                    store.record_operation(oid,s["job_id"],kind,"COMPENSATED_MOCK" if mode=="mock" else "COMPENSATED",confirmed[kind])
                    store.record_operation(oid+":compensate",s["job_id"],"compensate_"+kind,"VERIFIED",{})
                    event(s,"COMPENSATE",verified_status,{"operation_id":oid})
                    compensated.add(kind)
                except Exception:
                    # 시트 보상이 실패하면 시트가 가리키는 Drive 파일도 보존한다.
                    remaining=[{"kind":k,"operation_id":opid(s,k),"object":confirmed[k]}
                               for k in reversed(("drive","sheets","slack")) if k in confirmed and k not in compensated]
                    break
            if remaining:
                return stop("MANUAL_REQUIRED","drive_compensation_failed" if failed=="sheets" else "compensation_failed") | {"recovery":remaining}
            return stop("COMPENSATED" if confirmed else "FAILED")
        except Exception:
            return stop("MANUAL_REQUIRED","compensation_verification_failed")
    def finish(s):
        p=s["publication"]
        result=FinalResult(job_id=s["job_id"],product_id=s["selected_product"]["product_id"],
            script_version=s["script_version"],video_version=s["video_version"],
            drive_file_id=p["drive"]["file_id"],drive_url=p["drive"]["url"],
            sheet_row_key=p["sheets"]["row_key"],slack_message_id=p["slack"]["message_id"],
            used_credits=s["video_result"]["used_credits"])
        event(s,"JOB","SUCCEEDED_MOCK")
        return stop("SUCCEEDED")|{"final_result":model(result)}

    b=StateGraph(WorkflowState)
    nodes={"collect":collect,"prepare_product":product_review,"hitl1":waiting,"reselect":reselect,
           "select":select_product,"analyze":analyze,"hitl2":waiting,"analysis_feedback":feedback,
           "verified":verified,"plan":plan,"hitl3":waiting,"revise":revise,"approve_script":approve_script,
           "submit_video":submit_video,"poll_video":poll_video,"hitl4":waiting,"reject":reject,
           "check_publish":check_publish,"drive":lambda s:publish_step(s,"drive"),
           "sheets":lambda s:publish_step(s,"sheets"),"slack":lambda s:publish_step(s,"slack"),
           "recover":recover,"finish":finish}
    for name,func in nodes.items(): b.add_node(name,func)
    b.add_edge(START,"collect")
    def onward(node,next_node):
        b.add_conditional_edges(node,lambda s: "stop" if finished(s) else "next",{"stop":END,"next":next_node})
    onward("collect","prepare_product")
    b.add_edge("prepare_product","hitl1")
    b.add_conditional_edges("hitl1",route_action,{"approve":"select","reselect":"reselect","cancel":"reject"})
    onward("reselect","prepare_product")
    b.add_edge("select","analyze")
    onward("analyze","hitl2")
    b.add_conditional_edges("hitl2",route_action,{"approve":"verified","reanalyze":"analysis_feedback","reselect":"reselect","cancel":"reject"})
    b.add_edge("analysis_feedback","analyze")
    b.add_edge("verified","plan")
    onward("plan","hitl3")
    b.add_conditional_edges("hitl3",route_action,{"approve":"approve_script","revise":"revise","cancel":"reject"})
    onward("revise","plan")
    onward("approve_script","submit_video")
    onward("submit_video","poll_video")
    b.add_conditional_edges("poll_video",lambda s:"stop" if finished(s) else ("review" if s["status"]=="WAITING_VIDEO_APPROVAL" else "poll"),
                            {"stop":END,"review":"hitl4","poll":"poll_video"})
    b.add_conditional_edges("hitl4",route_action,{"approve":"check_publish","revise":"revise","cancel":"reject"})
    b.add_edge("check_publish","drive")
    for a,z in [("drive","sheets"),("sheets","slack"),("slack","finish")]:
        b.add_conditional_edges(a,lambda s:"stop" if finished(s) else ("recover" if s["status"]=="RECOVERING" else "next"),
                                {"stop":END,"recover":"recover","next":z})
    for n in ["recover","finish","reject"]: b.add_edge(n,END)
    return b.compile(checkpointer=checkpointer)
