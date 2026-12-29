"""인증 경계와 기존 StateGraph 실행을 연결. Store guard로 호출 직렬화.
승인 DB와 checkpoint 간 원자적 commit을 보장하지 않으므로 불확실하면 fail-closed.
"""
import json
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
from app.shared.schemas import ApprovalRecord, ReviewRequest, Candidate
from app.shared.contracts import validate_review, verify_analysis_selection
from .graph import build_graph

TERMINAL={"SUCCEEDED","REJECTED","NO_NEW_PRODUCTS","FAILED","MANUAL_REQUIRED","COMPENSATED"}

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
        self.graph=build_graph(self.store,collection or MockCollection(),creative or MockCreative(),video or MockVideo(),
                               publication or MockPublication(self.store),self.checkpointer,mode=mode,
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
