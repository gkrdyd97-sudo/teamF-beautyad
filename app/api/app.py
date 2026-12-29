"""로컬 전용 Mock API. 별도 trigger/approver bearer token, live mode 차단."""
import os
from contextlib import asynccontextmanager
from secrets import compare_digest
from typing import Literal
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.responses import FileResponse
from fastapi.openapi.utils import get_openapi
from pydantic import BaseModel, ConfigDict, Field, HttpUrl
from app.shared.schemas import ReviewRequest
from app.orchestration.workflow import Workflow, configured_workflow
from .artifacts import review_file, quality_report

class CancelRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    request_id:str=Field(min_length=1,max_length=160)
    reason:str=Field(min_length=1,max_length=2000)

class CreateJobRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    request_id:str=Field(min_length=1,max_length=160)
    source:Literal["oliveyoung","coupang"]
    source_url:HttpUrl="https://example.com/mock-ranking"
    limit:int=Field(default=20,ge=1,le=100)
    mode:Literal["mock"]="mock"
    fault:Literal["none","bad_analysis","video_timeout","drive_timeout","sheets_fail","compensation_fail","slack_unknown"]="none"

def create_app(workflow=None):
    trigger=os.environ.get("LOCAL_TRIGGER_TOKEN","")
    approver=os.environ.get("LOCAL_APPROVER_TOKEN","")
    actor=os.environ.get("LOCAL_APPROVER_ID","local-reviewer").strip()
    if not trigger or not approver or trigger==approver or any(t.startswith("replace-with-") for t in (trigger,approver)) or not actor:
        raise RuntimeError("서로 다른 LOCAL_TRIGGER_TOKEN, LOCAL_APPROVER_TOKEN 및 승인자 ID를 설정하세요")
    owned=workflow is None
    flow=workflow or configured_workflow()
    artifact_root=os.environ.get("VIDEO_ARTIFACT_ROOT","artifacts/video")
    @asynccontextmanager
    async def lifespan(app):
        try: yield
        finally:
            if owned: flow.close()
    app=FastAPI(title="TeamF Beauty AX - MOCK ONLY",version="0.3.0",lifespan=lifespan)
    def openapi():
        if app.openapi_schema: return app.openapi_schema
        schema=get_openapi(title=app.title,version=app.version,routes=app.routes)
        schema.setdefault("components",{}).setdefault("securitySchemes",{})["BearerAuth"]={"type":"http","scheme":"bearer",
            "description":"POST /jobs는 trigger 또는 approver. 승인/취소/복구는 approver 토큰."}
        for path,methods in schema["paths"].items():
            if path!="/health":
                for operation in methods.values():
                    if isinstance(operation,dict): operation["security"]=[{"BearerAuth":[]}]
        app.openapi_schema=schema
        return schema
    app.openapi=openapi

    @app.middleware("http")
    async def auth(request:Request,call_next):
        if request.method=="GET" and request.url.path in ("/health","/docs","/openapi.json","/redoc","/docs/oauth2-redirect"):
            return await call_next(request)
        header=request.headers.get("Authorization","")
        role=None
        for name,token in (("trigger",trigger),("approver",approver)):
            if compare_digest(header.encode(),f"Bearer {token}".encode()): role=name
        if role is None: return JSONResponse(status_code=401,content={"detail":"인증 필요"})
        if request.method=="POST" and request.url.path!="/jobs" and role!="approver":
            parts=request.url.path.strip("/").split("/")
            if len(parts)==3 and parts[0]=="jobs" and flow.store.get_job(parts[1]):
                flow.store.audit(parts[1],"REVIEW_AUTHORIZATION","DENIED",{"role":role})
            return JSONResponse(status_code=403,content={"detail":"승인 권한 없음"})
        request.state.role=role
        return await call_next(request)
    @app.get("/health")
    def health(): return {"status":"ok","mode":flow.mode}
    @app.post("/jobs",status_code=202)
    def create_job(body:CreateJobRequest):
        try: return flow.start(body.request_id,body.source,str(body.source_url),body.limit,body.fault)
        except ValueError as exc: raise HTTPException(409,str(exc)) from exc
    @app.get("/jobs")
    def jobs(limit:int=100):
        if not 1<=limit<=100: raise HTTPException(422,"limit는 1~100")
        return {"jobs":flow.list_jobs(limit)}
    @app.get("/jobs/{job_id}")
    def job(job_id:str):
        try: return flow.snapshot(job_id)
        except KeyError as exc: raise HTTPException(404,"job not found") from exc
    @app.get("/jobs/{job_id}/review")
    def review(job_id:str):
        r=job(job_id)["review"]
        if not r: raise HTTPException(404,"review not pending")
        return r
    @app.post("/jobs/{job_id}/review",status_code=202)
    def submit(job_id:str,body:ReviewRequest):
        try:
            if body.stage=="video" and body.action=="approve" and flow.mode!="mock":
                review_file(flow.snapshot(job_id),artifact_root)
            return flow.review(job_id,body,actor)
        except KeyError as exc: raise HTTPException(404,"job not found") from exc
        except (ValueError,OSError) as exc: raise HTTPException(409,str(exc)) from exc
    @app.post("/jobs/{job_id}/cancel",status_code=202)
    def cancel(job_id:str,body:CancelRequest):
        try: return flow.cancel(job_id,body.request_id,actor,body.reason)
        except KeyError as exc: raise HTTPException(404,"job not found") from exc
        except ValueError as exc: raise HTTPException(409,str(exc)) from exc
    @app.post("/jobs/{job_id}/reconcile",status_code=202)
    def reconcile(job_id:str):
        try: return flow.reconcile(job_id,actor)
        except KeyError as exc: raise HTTPException(404,"job not found") from exc
        except ValueError as exc: raise HTTPException(409,str(exc)) from exc
    @app.get("/jobs/{job_id}/review/video")
    def preview(job_id:str):
        try: return FileResponse(review_file(flow.snapshot(job_id),artifact_root),media_type="video/mp4",headers={"Cache-Control":"no-store"})
        except (KeyError,FileNotFoundError) as exc: raise HTTPException(404,"preview not available") from exc
        except ValueError as exc: raise HTTPException(409,str(exc)) from exc
    @app.get("/jobs/{job_id}/review/quality")
    def quality(job_id:str):
        try: return quality_report(flow.snapshot(job_id),artifact_root)
        except (KeyError,FileNotFoundError) as exc: raise HTTPException(404,"quality report not available") from exc
        except ValueError as exc: raise HTTPException(409,str(exc)) from exc
    @app.get("/jobs/{job_id}/result")
    def result(job_id:str):
        r=job(job_id)["payload"].get("final_result")
        if not r: raise HTTPException(404,"result not ready")
        return r
    @app.get("/jobs/{job_id}/events")
    def events(job_id:str):
        job(job_id)
        return {"audit_events":flow.store.audits(job_id),"operations":flow.store.operations(job_id)}
    return app
