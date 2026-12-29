"""기본은 Mock API. 실제 서비스는 명시적인 별도 factory로만 주입한다."""
import os
from contextlib import asynccontextmanager
from secrets import compare_digest
from typing import Literal
from uuid import uuid4
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.responses import FileResponse
from fastapi.openapi.utils import get_openapi
from pydantic import BaseModel, ConfigDict, Field, HttpUrl
from app.shared.schemas import ReviewRequest
from app.orchestration.workflow import Workflow, configured_workflow
from .artifacts import review_file, quality_report, cost_pending_file
from .tasks import TaskRunner

class CancelRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    request_id:str=Field(min_length=1,max_length=160)
    reason:str=Field(min_length=1,max_length=2000)

class CostConfirmation(BaseModel):
    model_config=ConfigDict(extra="forbid")
    request_id:str=Field(min_length=1,max_length=160)
    operation_id:str=Field(min_length=1,max_length=200)
    video_sha256:str=Field(pattern=r"^[a-f0-9]{64}$")
    used_credits_exact:float=Field(ge=0,le=10000)
    evidence:str=Field(min_length=1,max_length=4000)

class CreateJobRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    request_id:str=Field(min_length=1,max_length=160)
    source:Literal["oliveyoung","coupang"]
    source_url:HttpUrl=HttpUrl("https://example.com/mock-ranking")
    limit:int=Field(default=20,ge=1,le=100)
    mode:Literal["mock","integration"]="mock"
    fault:Literal["none","bad_analysis","video_timeout","drive_timeout","sheets_fail","compensation_fail","slack_unknown"]="none"

def create_app(workflow=None, *, background=False, allow_publication=True, require_model=False):
    trigger=os.environ.get("LOCAL_TRIGGER_TOKEN","")
    approver=os.environ.get("LOCAL_APPROVER_TOKEN","")
    actor=os.environ.get("LOCAL_APPROVER_ID","local-reviewer").strip()
    if not trigger or not approver or trigger==approver or any(t.startswith("replace-with-") for t in (trigger,approver)) or not actor:
        raise RuntimeError("서로 다른 LOCAL_TRIGGER_TOKEN, LOCAL_APPROVER_TOKEN 및 승인자 ID를 설정하세요")
    owned=workflow is None
    flow=workflow or configured_workflow()
    artifact_root=os.environ.get("VIDEO_ARTIFACT_ROOT","artifacts/video")
    runner=TaskRunner() if background else None
    def dispatch(request_id,payload,callback,*,approver_only=False):
        if runner:
            return runner.submit(request_id,payload,callback,approver_only=approver_only)
        return callback()
    def read(callback):
        return runner.read(callback) if runner else callback()
    @asynccontextmanager
    async def lifespan(app):
        try: yield
        finally:
            if runner: runner.close()
            if owned: flow.close()
    app=FastAPI(title="TeamF Beauty AX - "+flow.mode.upper(),version="0.3.0",lifespan=lifespan)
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
            def record_denial():
                if len(parts)==3 and parts[0]=="jobs" and flow.store.get_job(parts[1]):
                    flow.store.audit(parts[1],"REVIEW_AUTHORIZATION","DENIED",{"role":role})
            # A denied request must not wait behind a long generation lock.
            if not (runner and runner.busy):
                try: read(record_denial)
                except HTTPException: pass
            return JSONResponse(status_code=403,content={"detail":"승인 권한 없음"})
        request.state.role=role
        if runner and runner.busy and request.method=="GET" and not request.url.path.startswith("/tasks/"):
            return JSONResponse(
                status_code=409,content={"detail":"작업 처리 중입니다. task_id로 상태를 조회하세요."},headers={"Retry-After":"2"})
        return await call_next(request)
    @app.get("/health")
    def health(): return {"status":"ok","mode":flow.mode,"background":background,
                          "publication_enabled":allow_publication,"busy":bool(runner and runner.busy)}
    @app.get("/tasks/{task_id}")
    def task(task_id:str,request:Request):
        if runner is None: raise HTTPException(404,"비동기 티켓 미사용")
        return runner.get(task_id,approver=request.state.role=="approver")
    @app.post("/jobs",status_code=202)
    def create_job(body:CreateJobRequest):
        if body.mode!=flow.mode: raise HTTPException(422,"요청 모드와 서버 실행 모드 불일치")
        if flow.mode!="mock" and (body.source!="oliveyoung" or body.fault!="none"):
            raise HTTPException(422,"실제 통합은 oliveyoung 출처와 fault=none만 허용")
        try: return dispatch(body.request_id,{"route":"start","body":body.model_dump(mode="json")},
                             lambda:flow.start(body.request_id,body.source,str(body.source_url),body.limit,body.fault))
        except ValueError as exc: raise HTTPException(409,str(exc)) from exc
    @app.get("/jobs")
    def jobs(limit:int=100):
        if not 1<=limit<=100: raise HTTPException(422,"limit는 1~100")
        return read(lambda:{"jobs":flow.list_jobs(limit)})
    @app.get("/jobs/{job_id}")
    def job(job_id:str):
        try: return read(lambda:flow.snapshot(job_id))
        except KeyError as exc: raise HTTPException(404,"job not found") from exc
    @app.get("/jobs/{job_id}/review")
    def review(job_id:str):
        r=job(job_id)["review"]
        if not r: raise HTTPException(404,"review not pending")
        return r
    @app.post("/jobs/{job_id}/review",status_code=202)
    def submit(job_id:str,body:ReviewRequest):
        if require_model and body.stage=="analysis" and body.action=="approve" and "model:teamf" not in body.image_ids:
            raise HTTPException(422,"고정 모델 model:teamf를 특징·이미지 검토에서 함께 승인하세요")
        if body.stage=="video" and body.action=="approve" and not allow_publication:
            raise HTTPException(403,"영상 시험 전용: 외부 게시가 비활성화되어 있습니다")
        def apply():
            try:
                if body.stage=="video" and body.action=="approve" and flow.mode!="mock":
                    review_file(flow.snapshot(job_id),artifact_root)
                return flow.review(job_id,body,actor)
            except KeyError as exc: raise HTTPException(404,"job not found") from exc
            except (ValueError,OSError) as exc: raise HTTPException(409,str(exc)) from exc
        try:
            return dispatch(body.request_id,{"route":"review","job_id":job_id,"actor":actor,
                            "body":body.model_dump(mode="json")},apply,approver_only=True)
        except KeyError as exc: raise HTTPException(404,"job not found") from exc
        except (ValueError,OSError) as exc: raise HTTPException(409,str(exc)) from exc
    @app.post("/jobs/{job_id}/cancel",status_code=202)
    def cancel(job_id:str,body:CancelRequest):
        try: return dispatch(body.request_id,{"route":"cancel","job_id":job_id,"actor":actor,
                             "body":body.model_dump()},lambda:flow.cancel(job_id,body.request_id,actor,body.reason),approver_only=True)
        except KeyError as exc: raise HTTPException(404,"job not found") from exc
        except ValueError as exc: raise HTTPException(409,str(exc)) from exc
    @app.post("/jobs/{job_id}/reconcile",status_code=202)
    def reconcile(job_id:str):
        try: return dispatch("reconcile-"+uuid4().hex,{"route":"reconcile","job_id":job_id,"actor":actor},
                             lambda:flow.reconcile(job_id,actor),approver_only=True)
        except KeyError as exc: raise HTTPException(404,"job not found") from exc
        except ValueError as exc: raise HTTPException(409,str(exc)) from exc
    @app.post("/jobs/{job_id}/cost-confirmation",status_code=202)
    def confirm_cost(job_id:str,body:CostConfirmation):
        """검토자가 실제 비용을 확인한 뒤 같은 영상으로 HITL4 대기로 이동. 영상 재생성·승인·게시는 하지 않는다."""
        def apply():
            try:
                if flow.mode!="mock":
                    cost_pending_file(flow.snapshot(job_id),artifact_root)   # 디스크 영상 hash까지 확인
                return flow.confirm_cost(job_id,actor,body.request_id,body.operation_id,body.video_sha256,
                                         body.used_credits_exact,body.evidence)
            except KeyError as exc: raise HTTPException(404,"job not found") from exc
            except (ValueError,OSError) as exc: raise HTTPException(409,str(exc)) from exc
        try:
            return dispatch(body.request_id,{"route":"cost","job_id":job_id,"actor":actor,
                            "body":body.model_dump(mode="json")},apply,approver_only=True)
        except KeyError as exc: raise HTTPException(404,"job not found") from exc
        except (ValueError,OSError) as exc: raise HTTPException(409,str(exc)) from exc
    @app.get("/jobs/{job_id}/review/video")
    def preview(job_id:str):
        try: return FileResponse(read(lambda:review_file(flow.snapshot(job_id),artifact_root)),media_type="video/mp4",headers={"Cache-Control":"no-store"})
        except (KeyError,FileNotFoundError) as exc: raise HTTPException(404,"preview not available") from exc
        except ValueError as exc: raise HTTPException(409,str(exc)) from exc
    @app.get("/jobs/{job_id}/review/quality")
    def quality(job_id:str):
        try: return read(lambda:quality_report(flow.snapshot(job_id),artifact_root))
        except (KeyError,FileNotFoundError) as exc: raise HTTPException(404,"quality report not available") from exc
        except ValueError as exc: raise HTTPException(409,str(exc)) from exc
    @app.get("/jobs/{job_id}/result")
    def result(job_id:str):
        r=job(job_id)["payload"].get("final_result")
        if not r: raise HTTPException(404,"result not ready")
        return r
    @app.get("/jobs/{job_id}/cost-pending/video")
    def cost_preview(job_id:str,request:Request):
        if request.state.role!="approver": raise HTTPException(403,"검토자 권한 필요")
        try: return FileResponse(read(lambda:cost_pending_file(flow.snapshot(job_id),artifact_root)),
                                 media_type="video/mp4",headers={"Cache-Control":"no-store"})
        except (KeyError,FileNotFoundError) as exc: raise HTTPException(404,"비용 검토 영상 없음") from exc
        except ValueError as exc: raise HTTPException(409,str(exc)) from exc
    @app.get("/jobs/{job_id}/events")
    def events(job_id:str):
        def snapshot_events():
            job(job_id)
            return {"audit_events":flow.store.audits(job_id),"operations":flow.store.operations(job_id)}
        return read(snapshot_events)
    return app
