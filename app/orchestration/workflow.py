"""인증 경계와 StateGraph 실행을 연결. 한 프로세스에서 호출 직렬화.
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
    def __init__(self, db_path=":memory:", checkpoint_path=":memory:", *, collection=None, creative=None, video=None):
        self.store=SQLiteStore(db_path)
        self.checkpoint_connection=sqlite3.connect(checkpoint_path,check_same_thread=False,timeout=10)
        self.checkpointer=SqliteSaver(self.checkpoint_connection)
        self.lock=RLock()
        self.graph=build_graph(self.store,collection or MockCollection(),creative or MockCreative(),video or MockVideo(),
                               MockPublication(self.store),self.checkpointer)

    def close(self):
        self.checkpoint_connection.close()
        self.store.close()

    @staticmethod
    def config(job_id):
        return {"configurable":{"thread_id":job_id},"recursion_limit":100}
    def snapshot(self,job_id,*,ignore_pending=False):
        with self.lock:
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
            return {"job_id":job_id,"mode":"mock","status":status,"review":review,
                    "next_nodes":list(state.next or []),"payload":{k:v for k,v in values.items() if k not in ("review","decision","status")}}

    def start(self,request_id,source,source_url,limit=20,fault="none"):
        args={"source":source,"source_url":source_url,"limit":limit,"fault":fault}
        with self.lock:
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
        with self.lock:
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
