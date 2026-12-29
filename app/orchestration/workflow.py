"""인증 경계와 기존 StateGraph 실행을 연결. Store guard로 호출 직렬화.
승인 DB와 checkpoint 간 원자적 commit을 보장하지 않으므로 불확실하면 fail-closed.
"""
import json
import math
import sqlite3
import uuid
from datetime import datetime, timezone
from threading import RLock
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from app.database.store import SQLiteStore, dump
from app.collection.mock import MockCollection
from app.creative.mock import MockCreative
from app.video.mock import MockVideo
from app.integrations.mock import MockPublication
from app.shared.schemas import ApprovalRecord, ReviewRequest, Candidate, VideoRequest, VideoResult
from app.shared.contracts import validate_review, verify_analysis_selection
from .graph import build_graph, make_review, storage_plan_for

TERMINAL={"SUCCEEDED","REJECTED","NO_NEW_PRODUCTS","FAILED","MANUAL_REQUIRED","COMPENSATED"}
COST_PENDING=("credit_usage_unverified","missing_credit_usage")

class Workflow:
    def __init__(self, db_path=":memory:", checkpoint_path=":memory:", *, collection=None, creative=None, video=None,
                 publication=None, store=None, checkpointer=None, checkpoint_connection=None,
                 mode="mock", poll_interval=0, poll_deadline=600, usage_basis=None):
        if mode not in ("mock", "integration"):
            raise ValueError("지원하지 않는 실행 모드")
        if mode == "integration" and poll_interval < 1:
            raise ValueError("실제 연동은 1초 이상 조회 간격 필요")
        if getattr(publication,"external",False) and mode!="integration":
            raise ValueError("외부 publication은 명시적 integration 모드에서만 주입 가능")
        self.mode=mode
        self.store=store or SQLiteStore(db_path)
        self.checkpoint_connection=checkpoint_connection
        if checkpointer is None:
            self.checkpoint_connection=sqlite3.connect(checkpoint_path,check_same_thread=False,timeout=10)
            checkpointer=SqliteSaver(self.checkpoint_connection)
        self.checkpointer=checkpointer
        self.lock=RLock()
        publication=publication or MockPublication(self.store)
        self.storage_plan=storage_plan_for(publication)
        self.graph=build_graph(self.store,collection or MockCollection(),creative or MockCreative(),video or MockVideo(),
                               publication,self.checkpointer,mode=mode,
                               poll_interval=poll_interval,poll_deadline=poll_deadline,
                               usage_basis=usage_basis or ("mock" if mode=="mock" else "unverified"))

    @classmethod
    def postgres(cls, dsn, *, checkpoint_dsn=None, **kwargs):
        import psycopg
        from psycopg.rows import dict_row
        from langgraph.checkpoint.postgres import PostgresSaver
        from app.database.postgres import PostgreSQLStore
        store=PostgreSQLStore(dsn)
        connection=None
        try:
            connection=psycopg.connect(checkpoint_dsn or dsn,autocommit=True,prepare_threshold=0,row_factory=dict_row)
            saver=PostgresSaver(connection)
            with store.guard():
                saver.setup()
            return cls(store=store,checkpointer=saver,checkpoint_connection=connection,**kwargs)
        except BaseException:
            if connection: connection.close()
            store.close()
            raise

    def close(self):
        if self.checkpoint_connection: self.checkpoint_connection.close()
        self.store.close()

    @staticmethod
    def config(job_id):
        return {"configurable":{"thread_id":job_id},"recursion_limit":100}
    def snapshot(self,job_id,*,ignore_pending=False):
        with self.lock, self.store.guard():
            if not self.store.get_job(job_id): raise KeyError(job_id)
            state=self.graph.get_state(self.config(job_id))
            values=dict(state.values or {})
            review=values.get("review")
            status=values.get("status","MANUAL_REQUIRED")
            # 중단된 사람이 승인 가능한 노드인지 확인한다.
            on_gate=bool(state.next and all(n in ("hitl1","hitl2","hitl3","hitl4") for n in state.next)
                         and any(t.interrupts for t in state.tasks))
            if (self.store.pending_decision(job_id) and not ignore_pending) or (status not in TERMINAL and not on_gate):
                status="MANUAL_REQUIRED"
                review=None
                values["error"]="checkpoint_or_approval_reconciliation_required"
            if status in TERMINAL: review=None
            return {"job_id":job_id,"mode":self.mode,"status":status,"review":review,
                    "next_nodes":list(state.next or []),"payload":{k:v for k,v in values.items() if k not in ("review","decision","status")}}

    def start(self,request_id,source,source_url,limit=20,fault="none"):
        args={"source":source,"source_url":source_url,"limit":limit,"fault":fault}
        with self.lock, self.store.guard():
            job_id,created=self.store.get_or_create_job("job-"+uuid.uuid4().hex,request_id,args)
            if created:
                self.store.audit(job_id,"TRIGGER","ACCEPTED",{"request_id":request_id,"source":source})
                try:
                    self.graph.invoke({"job_id":job_id,"input":args,"status":"COLLECTING"},config=self.config(job_id))
                except Exception as exc:
                    self.store.audit(job_id,"GRAPH","ERROR",{"type":type(exc).__name__})
            return self.snapshot(job_id)

    def review(self,job_id,request:ReviewRequest,actor_id:str):
        request=ReviewRequest.model_validate(request.model_dump())
        if not actor_id.strip(): raise ValueError("승인자 ID 필요")
        with self.lock, self.store.guard():
            if not self.store.get_job(job_id): raise KeyError(job_id)
            raw=request.model_dump(mode="json")
            existing=self.store.decision(request.request_id)
            if existing:
                if (existing["job_id"],existing["actor_id"],existing["request"])!=(job_id,actor_id,dump(raw)):
                    raise ValueError("중복 request_id 내용/승인자 불일치")
                if existing["response"] is None:
                    raise ValueError("승인 처리 중단: 운영자 checkpoint 대조 필요")
                return json.loads(existing["response"])
            snap=self.snapshot(job_id)
            rev=snap["review"]
            if not rev: raise ValueError("유효한 승인 대기 상태가 아닙니다")
            validate_review(request,review_id=rev["review_id"],stage=rev["stage"],target_hash=rev["target_hash"])
            if self.store.decision_for_review(request.review_id): raise ValueError("이미 처리된 검토")
            record=ApprovalRecord(approval_id="approval-"+uuid.uuid4().hex,job_id=job_id,review_id=request.review_id,
                request_id=request.request_id,stage=request.stage,action=request.action,target_hash=request.target_hash,
                actor_id=actor_id,created_at=datetime.now(timezone.utc))
            products={p["product_id"] for p in snap["payload"].get("products",[])}
            if request.stage=="product":
                if request.product_id and request.product_id not in products: raise ValueError("현재 후보에 없는 상품")
            if request.stage=="analysis" and request.action=="approve":
                verify_analysis_selection([Candidate.model_validate(snap["payload"]["analysis"])],request,record)
            # 먼저 DB에 승인 결정을 보존한다. 이후 실패는 자동 재개 금지.
            self.store.claim_decision(request.request_id,request.review_id,job_id,actor_id,raw,record.model_dump(mode="json"))
            self.store.audit(job_id,"REVIEW_DECISION",request.action,{"stage":request.stage,"review_id":request.review_id,
                    "request_id":request.request_id,"actor_id":actor_id,"target_hash":request.target_hash})
            try:
                self.graph.invoke(Command(resume={"request":raw,"record":record.model_dump(mode="json")}),config=self.config(job_id))
                result=self.snapshot(job_id,ignore_pending=True)
                self.store.complete_decision(request.request_id,result)
                return result
            except Exception as exc:
                self.store.audit(job_id,"GRAPH_RESUME","ERROR",{"type":type(exc).__name__,"review_id":request.review_id})
                return self.snapshot(job_id)

    def list_jobs(self, limit=100):
        with self.lock, self.store.guard():
            return [self.snapshot(row["job_id"]) for row in self.store.list_jobs(limit)]

    def cancel(self, job_id, request_id, actor_id, reason):
        with self.lock, self.store.guard():
            old=self.store.decision(request_id)
            if old:
                request=ReviewRequest.model_validate_json(old["request"])
                if request.action!="cancel" or request.feedback!=reason:
                    raise ValueError("취소 요청 ID 충돌")
            else:
                snapshot=self.snapshot(job_id)
                review=snapshot["review"]
                if not review: raise ValueError("현재 취소 가능한 승인 대기 상태가 아닙니다")
                request=ReviewRequest(request_id=request_id,review_id=review["review_id"],stage=review["stage"],
                    target_hash=review["target_hash"],action="cancel",feedback=reason)
            return self.review(job_id,request,actor_id)

    def confirm_cost(self, job_id, actor_id, request_id, operation_id, video_sha256, used_credits_exact, evidence):
        """비용 미확인으로 멈춘 완료 영상의 실제 비용을 검토자가 확인하고, 영상을 다시 만들지 않고 HITL4로 옮긴다.

        확인 기록은 operations(kind=cost, '<operation_id>:cost')에 한 번만 남는다. 같은 요청의 재전송은 같은 결과,
        다른 내용·다른 영상 hash·다른 작업 ID는 거절. 한도 초과는 기록 후 MANUAL_REQUIRED(credit_over_limit)로 막는다.
        승인을 대신하지 않는다: HITL4 영상 승인과 게시 허가는 그대로 사람이 따로 한다.
        """
        if not actor_id.strip(): raise ValueError("비용 확인자 필요")
        if not (evidence or "").strip(): raise ValueError("비용 근거 필요")
        exact=round(float(used_credits_exact),2)
        if not 0<=exact<=10000: raise ValueError("실제 비용 범위 오류")
        body={"request_id":request_id,"operation_id":operation_id,"video_sha256":video_sha256,
              "used_credits_exact":exact,"evidence":evidence.strip()}
        oid=f"{operation_id}:cost"
        with self.lock, self.store.guard():
            if not self.store.get_job(job_id): raise KeyError(job_id)
            state=self.graph.get_state(self.config(job_id))
            values=dict(state.values or {})
            waiting=not state.next and values.get("status")=="MANUAL_REQUIRED" and values.get("error") in COST_PENDING
            old=self.store.operation(oid)
            if old:
                if old["job_id"]!=job_id or old["payload"].get("request")!=body:
                    raise ValueError("이미 다른 비용 확인 기록이 있습니다")
                if old["status"]=="CONFIRMED" and waiting:   # 기록 후 상태 이동 전에 끊긴 경우만 이동을 마저 한다
                    return self._move_to_video_review(job_id,values,old["payload"])
                return self.snapshot(job_id)
            if not waiting: raise ValueError("비용 확인 대기 상태가 아닙니다")
            video=values.get("video_result") or {}
            req=values.get("video_request") or {}
            if video.get("status")!="COMPLETED" or (video.get("operation_id"),video.get("video_version"))!=(
                    req.get("operation_id"),req.get("video_version")):
                raise ValueError("영상 작업 기록 불일치")
            if operation_id!=video["operation_id"]: raise ValueError("다른 영상 작업 ID")
            if video_sha256!=video.get("video_sha256"): raise ValueError("다른 영상 hash")
            limit=VideoRequest.model_validate(req).approved_script.script.credit_limit
            record={"request":body,"used_credits":math.ceil(exact),"used_credits_exact":exact,
                    "measured_credits":video.get("used_credits"),"credit_limit":limit,"basis":"reviewer_confirmed",
                    "confirmed_by":actor_id,"confirmed_at":datetime.now(timezone.utc).isoformat()}
            if not self.store.claim_operation(oid,job_id,"cost",{"request":body}):
                raise ValueError("비용 확인 기록 충돌")
            if record["used_credits"]>limit:
                self.store.record_operation(oid,job_id,"cost","OVER_LIMIT",record)
                self.store.audit(job_id,"COST_CONFIRM","OVER_LIMIT",record)
                self.graph.update_state(self.config(job_id),{"error":"credit_over_limit"},as_node="poll_video")
                return self.snapshot(job_id)
            self.store.record_operation(oid,job_id,"cost","CONFIRMED",record)
            self.store.audit(job_id,"COST_CONFIRM","CONFIRMED",record)
            return self._move_to_video_review(job_id,values,record)

    def _move_to_video_review(self, job_id, values, record):
        video=VideoResult.model_validate({**values["video_result"],"used_credits":record["used_credits"]})
        target={"video":video.model_dump(mode="json"),"storage_plan":self.storage_plan}
        update=make_review(values,"video",target,"WAITING_VIDEO_APPROVAL",video_result=target["video"],
                           credit_usage_basis="reviewer_confirmed",error="")
        # poll_video가 끝난 것처럼 기록해 기존 간선(poll_video → hitl4)으로 간다. 영상 노드는 다시 실행하지 않는다.
        self.graph.update_state(self.config(job_id),update,as_node="poll_video")
        self.graph.invoke(None,config=self.config(job_id))
        return self.snapshot(job_id)

    def reconcile(self, job_id, actor_id):
        """승인 원장과 gate checkpoint가 확실히 일치할 때만 복구. 중간 노드는 재실행 금지."""
        if not actor_id.strip(): raise ValueError("복구 승인자 필요")
        with self.lock, self.store.guard():
            if not self.store.get_job(job_id): raise KeyError(job_id)
            pending=self.store.pending_decision(job_id)
            if not pending: return self.snapshot(job_id)
            request=json.loads(pending["request"])
            record=json.loads(pending["record"])
            # 불완전하거나 위변조된 원장은 자동 처리하지 않는다.
            parsed_request=ReviewRequest.model_validate(request)
            parsed_record=ApprovalRecord.model_validate(record)
            if (parsed_record.job_id, parsed_record.actor_id, parsed_record.request_id, parsed_record.review_id,
                parsed_record.stage, parsed_record.action, parsed_record.target_hash) != (
                job_id, pending["actor_id"], pending["request_id"], parsed_request.review_id,
                parsed_request.stage, parsed_request.action, parsed_request.target_hash):
                raise ValueError("승인 원장 불일치")
            state=self.graph.get_state(self.config(job_id))
            values=dict(state.values or {})
            current=values.get("review")
            at_gate=bool(state.next and all(n in ("hitl1","hitl2","hitl3","hitl4") for n in state.next)
                         and any(t.interrupts for t in state.tasks))
            applied=(values.get("last_decision") or values.get("decision") or {})=={"request":request,"record":record}
            if applied and (at_gate or values.get("status") in TERMINAL):
                response=self.snapshot(job_id,ignore_pending=True)
            elif at_gate and current and current["review_id"]==request["review_id"]:
                validate_review(parsed_request,review_id=current["review_id"],stage=current["stage"],target_hash=current["target_hash"])
                if parsed_request.stage=="product" and parsed_request.product_id and parsed_request.product_id not in {
                    p["product_id"] for p in values.get("products",[])}:
                    raise ValueError("복구 상품 불일치")
                if parsed_request.stage=="analysis" and parsed_request.action=="approve":
                    verify_analysis_selection([Candidate.model_validate(values["analysis"])],parsed_request,parsed_record)
                self.graph.invoke(Command(resume={"request":request,"record":record}),config=self.config(job_id))
                response=self.snapshot(job_id,ignore_pending=True)
            else:
                self.store.audit(job_id,"RECONCILE","MANUAL_REQUIRED",{"actor_id":actor_id,"next_nodes":list(state.next)})
                return self.snapshot(job_id)
            self.store.complete_decision(request["request_id"],response)
            self.store.audit(job_id,"RECONCILE","COMPLETED",{"actor_id":actor_id,"request_id":request["request_id"]})
            return response


def configured_workflow():
    """기본 API는 Mock adapter 유지. 저장 backend만 환경설정으로 선택."""
    import os
    if os.environ.get("WORKFLOW_BACKEND", "sqlite") == "postgres":
        dsn=os.environ.get("DATABASE_URL", "")
        if not dsn: raise RuntimeError("PostgreSQL DATABASE_URL 필요")
        return Workflow.postgres(dsn,checkpoint_dsn=os.environ.get("CHECKPOINT_DATABASE_URL") or None)
    if os.environ.get("WORKFLOW_BACKEND", "sqlite") != "sqlite":
        raise RuntimeError("WORKFLOW_BACKEND는 sqlite/postgres만 지원")
    return Workflow(os.environ.get("WORKFLOW_DB_PATH","beauty-workflow.db"),
                    os.environ.get("CHECKPOINT_DB_PATH","beauty-checkpoints.db"))
