"""C opt-in wiring/async transport. Never contact real A/B/provider services."""
import hashlib
import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api.app import create_app
from app.api.artifacts import cost_pending_file
from app.api.integration import build_workflow, preflight
from app.api.tasks import TaskRunner
from app.integrations.disabled import DisabledPublication
from app.orchestration.workflow import Workflow
from app.shared.schemas import VideoResult
from tests.c_helpers import request


class TaskRunnerTest(unittest.TestCase):
    def setUp(self):
        self.runner = TaskRunner()
        self.addCleanup(self.runner.close)

    def wait(self, ticket):
        for _ in range(200):
            result = self.runner.get(ticket["task_id"], approver=True)
            if result["status"] != "RUNNING":
                return result
            time.sleep(.01)
        self.fail("worker did not finish")

    def test_replay_conflict_and_one_active_operation(self):
        entered, release = Event(), Event()
        self.addCleanup(release.set)
        def work():
            entered.set()
            release.wait(5)
            return {"job_id": "one"}
        callback = Mock(side_effect=work)
        first = self.runner.submit("same", {"body": 1}, callback, approver_only=True)
        self.assertTrue(entered.wait(1))
        self.assertEqual(self.runner.submit("same", {"body": 1}, callback), first)
        with self.assertRaises(HTTPException) as conflict:
            self.runner.submit("same", {"body": 2}, callback)
        self.assertEqual(conflict.exception.status_code, 409)
        with self.assertRaises(HTTPException):
            self.runner.submit("other", {}, callback)
        with self.assertRaises(HTTPException) as denied:
            self.runner.get(first["task_id"], approver=False)
        self.assertEqual(denied.exception.status_code, 403)
        release.set()
        self.assertEqual(self.wait(first)["result"], {"job_id": "one"})
        self.runner.submit("same", {"body": 1}, callback)
        callback.assert_called_once()

    def test_error_is_preserved_without_secrets_or_retry(self):
        callback = Mock(side_effect=RuntimeError("a-private-token"))
        ticket = self.runner.submit("bad", {}, callback)
        result = self.wait(ticket)
        self.assertEqual(result["status"], "ERROR")
        self.assertNotIn("a-private-token", str(result))
        self.runner.submit("bad", {}, callback)
        callback.assert_called_once()

    def test_capacity_and_missing_ticket_fail_closed(self):
        self.runner.capacity = 1
        ticket = self.runner.submit("one", {}, lambda: {})
        self.wait(ticket)
        with self.assertRaises(HTTPException) as full:
            self.runner.submit("two", {}, lambda: {})
        self.assertEqual(full.exception.status_code, 503)
        with self.assertRaises(HTTPException) as missing:
            self.runner.get("missing", approver=True)
        self.assertEqual(missing.exception.status_code, 404)


class BackgroundApiTest(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ, {"LOCAL_TRIGGER_TOKEN":"live-test-trigger",
                                   "LOCAL_APPROVER_TOKEN":"live-test-approver","LOCAL_APPROVER_ID":"tester"})
        env.start()
        self.addCleanup(env.stop)
        self.flow=Workflow()
        self.addCleanup(self.flow.close)
        self.client=TestClient(create_app(self.flow, background=True))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.approver={"Authorization":"Bearer live-test-approver"}
        self.trigger={"Authorization":"Bearer live-test-trigger"}

    def result(self, ticket):
        self.assertIn("task_id", ticket)
        for _ in range(200):
            response=self.client.get("/tasks/"+ticket["task_id"], headers=self.approver)
            self.assertEqual(response.status_code,200,response.text)
            body=response.json()
            if body["status"]!="RUNNING":
                self.assertEqual(body["status"],"COMPLETED",body)
                return body["result"]
            time.sleep(.01)
        self.fail("API worker did not finish")

    def test_four_gates_same_job_and_duplicate_review(self):
        response=self.client.post("/jobs",json={"request_id":"async-start","source":"oliveyoung"},headers=self.trigger)
        state=self.result(response.json())
        job_id=state["job_id"]
        for _ in range(4):
            body=request(state).model_dump(mode="json")
            endpoint=f"/jobs/{job_id}/review"
            denied=self.client.post(endpoint,json=body,headers=self.trigger)
            self.assertEqual(denied.status_code,403)
            response=self.client.post(endpoint,json=body,headers=self.approver)
            self.assertEqual(response.status_code,202,response.text)
            ticket=response.json()
            state=self.result(ticket)
            replay=self.client.post(endpoint,json=body,headers=self.approver).json()
            self.assertEqual(replay["task_id"],ticket["task_id"])
            self.assertEqual(state["job_id"],job_id)
        self.assertEqual(state["status"],"SUCCEEDED")
        self.assertEqual(len(self.flow.store.operations(job_id)),4)

    def test_long_call_returns_ticket_and_status_without_workflow_lock(self):
        entered, release=Event(), Event()
        original=self.flow.start
        def start(*args):
            entered.set()
            release.wait(5)
            return original(*args)
        with patch.object(self.flow,"start",side_effect=start):
            try:
                response=self.client.post("/jobs",json={"request_id":"slow","source":"oliveyoung"},headers=self.trigger)
                self.assertEqual(response.status_code,202)
                self.assertTrue(entered.wait(1))
                ticket=response.json()
                self.assertEqual(self.client.get("/tasks/"+ticket["task_id"],headers=self.trigger).json()["status"],"RUNNING")
                self.assertTrue(self.client.get("/health").json()["busy"])
                self.assertEqual(self.client.get("/jobs",headers=self.approver).status_code,409)
                self.assertEqual(self.client.post("/jobs/unknown/reconcile",headers=self.trigger).status_code,403)
            finally:
                release.set()
            self.result(ticket)

    def test_mock_default_rejects_integration_request(self):
        response=self.client.post("/jobs",json={"request_id":"wrong","source":"oliveyoung","mode":"integration"},headers=self.trigger)
        self.assertEqual(response.status_code,422)
        self.assertFalse(self.flow.list_jobs())

    def test_publication_disabled_cannot_approve(self):
        with TestClient(create_app(self.flow,allow_publication=False)) as client:
            state=self.flow.start("disabled","oliveyoung","https://example.com")
            for _ in range(3):
                state=self.flow.review(state["job_id"],request(state),"tester")
            response=client.post(f"/jobs/{state['job_id']}/review",json=request(state).model_dump(mode="json"),headers=self.approver)
            self.assertEqual(response.status_code,403)
            self.assertEqual(self.flow.snapshot(state["job_id"])["status"],"WAITING_VIDEO_APPROVAL")

    def test_model_is_required_by_opt_in_policy(self):
        with TestClient(create_app(self.flow,require_model=True)) as client:
            state=self.flow.start("model","oliveyoung","https://example.com")
            state=self.flow.review(state["job_id"],request(state),"tester")
            response=client.post(f"/jobs/{state['job_id']}/review",json=request(state).model_dump(mode="json"),headers=self.approver)
            self.assertEqual(response.status_code,422)

    def test_integration_video_stops_for_cost_and_can_be_inspected_without_publish(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"synthetic.mp4"
            content=b"\x00\x00\x00\x18ftypisom"+b"synthetic-test-only"
            path.write_bytes(content)
            class Video:
                def submit_video(self, req):
                    return VideoResult(operation_id=req.operation_id,video_version=req.video_version,
                                       provider_task_id="fake-task",status="COMPLETED",artifact_ref=str(path),
                                       video_sha256=hashlib.sha256(content).hexdigest(),used_credits=1)
                def get_video_status(self,*args):
                    raise AssertionError("already complete: no extra query or submit")
            with patch.dict(os.environ,{"VIDEO_ARTIFACT_ROOT":tmp}):
                flow=Workflow(mode="integration",poll_interval=1,usage_basis="unverified",video=Video(),
                              publication=DisabledPublication())
                try:
                    with TestClient(create_app(flow,background=True,allow_publication=False)) as client:
                        previous=self.client
                        self.client=client
                        try:
                            ticket=client.post("/jobs",json={"request_id":"real-mode-fake-boundaries",
                                "source":"oliveyoung","source_url":"https://example.com","mode":"integration"},headers=self.trigger).json()
                            state=self.result(ticket)
                            for _ in range(3):
                                state=self.result(client.post(f"/jobs/{state['job_id']}/review",
                                    json=request(state).model_dump(mode="json"),headers=self.approver).json())
                            self.assertEqual(state["status"],"MANUAL_REQUIRED")
                            self.assertEqual(state["payload"]["error"],"credit_usage_unverified")
                            self.assertIsNone(state["review"])
                            endpoint=f"/jobs/{state['job_id']}/cost-pending/video"
                            self.assertEqual(client.get(endpoint,headers=self.trigger).status_code,403)
                            response=client.get(endpoint,headers=self.approver)
                            self.assertEqual(response.status_code,200,response.text)
                            self.assertEqual(response.content,content)
                            self.assertEqual([o["kind"] for o in flow.store.operations(state["job_id"])],["video"])
                        finally:
                            self.client=previous
                finally:
                    flow.close()


    def cost_flow(self, tmp, used=1):
        path=Path(tmp)/"synthetic.mp4"
        content=b"\x00\x00\x00\x18ftypisom"+b"synthetic-test-only"
        path.write_bytes(content)
        calls=[]
        class Video:
            def submit_video(self, req):
                calls.append(req.operation_id)
                return VideoResult(operation_id=req.operation_id,video_version=req.video_version,
                                   provider_task_id="fake-task",status="COMPLETED",artifact_ref=str(path),
                                   video_sha256=hashlib.sha256(content).hexdigest(),used_credits=used)
            def get_video_status(self,*args):
                raise AssertionError("already complete: no extra query or submit")
        flow=Workflow(mode="integration",poll_interval=1,usage_basis="unverified",video=Video())
        return flow, calls, hashlib.sha256(content).hexdigest()

    def test_reviewer_cost_confirmation_moves_same_video_to_hitl4_then_publish(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ,{"VIDEO_ARTIFACT_ROOT":tmp}):
            flow, calls, sha=self.cost_flow(tmp)
            try:
                with TestClient(create_app(flow,background=True)) as client:
                    previous, self.client = self.client, client
                    try:
                        state=self.result(client.post("/jobs",json={"request_id":"cost-1","source":"oliveyoung",
                            "source_url":"https://example.com","mode":"integration"},headers=self.trigger).json())
                        for _ in range(3):
                            state=self.result(client.post(f"/jobs/{state['job_id']}/review",
                                json=request(state).model_dump(mode="json"),headers=self.approver).json())
                        job_id=state["job_id"]
                        op=state["payload"]["video_result"]["operation_id"]
                        self.assertEqual(state["payload"]["error"],"credit_usage_unverified")
                        endpoint=f"/jobs/{job_id}/cost-confirmation"
                        body={"request_id":"cost-ok","operation_id":op,"video_sha256":sha,
                              "used_credits_exact":1.6,"evidence":"Higgsfield 거래 내역 합계(테스트 값)"}
                        self.assertEqual(client.post(endpoint,json=body,headers=self.trigger).status_code,403)
                        bad=client.post(endpoint,json={**body,"request_id":"cost-bad-hash","video_sha256":"0"*64},
                                        headers=self.approver).json()
                        self.assertEqual(self.task_error(client,bad),409)
                        bad=client.post(endpoint,json={**body,"request_id":"cost-bad-op","operation_id":op+"x"},
                                        headers=self.approver).json()
                        self.assertEqual(self.task_error(client,bad),409)
                        ticket=client.post(endpoint,json=body,headers=self.approver).json()
                        state=self.result(ticket)
                        self.assertEqual((state["status"],state["review"]["stage"]),("WAITING_VIDEO_APPROVAL","video"))
                        self.assertEqual(state["payload"]["video_result"]["used_credits"],2)   # 1.6 → 2, Mock 대본 한도 2 이내
                        self.assertEqual(state["payload"]["credit_usage_basis"],"reviewer_confirmed")
                        self.assertEqual(client.post(endpoint,json=body,headers=self.approver).json()["task_id"],
                                         ticket["task_id"])   # 같은 요청 재전송은 같은 티켓
                        again=client.post(endpoint,json={**body,"request_id":"cost-2","used_credits_exact":1.2},
                                          headers=self.approver).json()
                        self.assertEqual(self.task_error(client,again),409)   # 다른 내용의 두 번째 확인 거절
                        cost=[o for o in flow.store.operations(job_id) if o["kind"]=="cost"]
                        self.assertEqual(len(cost),1)
                        self.assertEqual(cost[0]["status"],"CONFIRMED")
                        self.assertEqual(calls,[op])   # 영상은 한 번만 제출
                        state=self.result(client.post(f"/jobs/{job_id}/review",
                            json=request(state).model_dump(mode="json"),headers=self.approver).json())
                        self.assertEqual(state["status"],"SUCCEEDED")
                        self.assertEqual(state["payload"]["final_result"]["used_credits"],2)
                        self.assertEqual(calls,[op])
                    finally:
                        self.client=previous
            finally:
                flow.close()

    def test_cost_over_limit_blocks_publication(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ,{"VIDEO_ARTIFACT_ROOT":tmp}):
            flow, calls, sha=self.cost_flow(tmp)
            try:
                state=flow.start("cost-over","oliveyoung","https://example.com")
                for _ in range(3):
                    state=flow.review(state["job_id"],request(state),"tester")
                op=state["payload"]["video_result"]["operation_id"]
                state=flow.confirm_cost(state["job_id"],"tester","over",op,sha,9999,"거래 내역")
                self.assertEqual((state["status"],state["payload"]["error"],state["review"]),
                                 ("MANUAL_REQUIRED","credit_over_limit",None))
                self.assertEqual([o["status"] for o in flow.store.operations(state["job_id"]) if o["kind"]=="cost"],
                                 ["OVER_LIMIT"])
                with self.assertRaises(ValueError):
                    flow.confirm_cost(state["job_id"],"tester","over-2",op,sha,1,"다시")
                self.assertEqual(len(calls),1)
            finally:
                flow.close()

    def task_error(self, client, ticket):
        if "task_id" not in ticket:
            return 409
        for _ in range(200):
            body=client.get("/tasks/"+ticket["task_id"],headers=self.approver).json()
            if body["status"]!="RUNNING":
                return body.get("error",{}).get("status_code") if body["status"]=="ERROR" else body["status"]
            time.sleep(.01)


class LiveWiringTest(unittest.TestCase):
    def test_preflight_never_connects_and_does_not_leak_secrets(self):
        with patch.dict(os.environ,{"OPENAI_API_KEY":"never-print-this"},clear=True), \
             patch("httpx.Client.request",side_effect=AssertionError("network forbidden")):
            report=preflight()
        self.assertFalse(report["ready"])
        self.assertEqual(report["network_calls"],0)
        self.assertNotIn("never-print-this",str(report))

    def test_missing_approval_prevents_assembly(self):
        with patch("app.api.integration.preflight",return_value={"ready":False,"errors":["not approved"]}), \
             patch("app.api.integration.assemble") as assemble:
            with self.assertRaises(RuntimeError):
                build_workflow()
            assemble.assert_not_called()

    def test_explicit_wiring_uses_real_services_without_automatic_calls(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ,{
                "LIVE_WORKFLOW_DB":str(Path(tmp)/"w.db"),"LIVE_CHECKPOINT_DB":str(Path(tmp)/"c.db"),
                "VIDEO_ARTIFACT_ROOT":str(Path(tmp)/"video"),"HIGGSFIELD_MCP_TOKEN":"test-token"}), \
             patch("app.api.integration.preflight",return_value={"ready":True,"publication_enabled":False}), \
             patch("app.collection.service.BeautyCollection") as collection, \
             patch("app.creative.service.BeautyCreative") as creative, \
             patch("app.video.service.HiggsfieldVideo") as video, \
             patch("app.video.service.HiggsfieldMcp"), \
             patch("app.video.teamf.WithModel") as model, \
             patch("app.api.integration.assemble") as assemble:
            flow, v, publication=build_workflow()
            kwargs=assemble.call_args.kwargs
            self.assertIs(kwargs["collection"],model.return_value)
            self.assertIs(kwargs["creative"],creative.return_value)
            self.assertIs(kwargs["video"],video.return_value)
            self.assertIsInstance(publication,DisabledPublication)
            self.assertEqual(kwargs["usage_basis"],"unverified")
            self.assertIsNone(video.call_args.kwargs["voice"])
            self.assertFalse(video.call_args.kwargs["music"])
            collection.return_value.collect_products.assert_not_called()
            video.return_value.submit_video.assert_not_called()
            creative.return_value.generate_script.assert_not_called()

    def test_live_audio_adds_voice_and_its_cost_to_script_approval(self):
        from app.video.narration import DEFAULT_ENGINE, DEFAULT_VOICE
        from app.video.production import Production
        with TemporaryDirectory() as tmp, patch.dict(os.environ,{
                "LIVE_WORKFLOW_DB":str(Path(tmp)/"w.db"),"LIVE_CHECKPOINT_DB":str(Path(tmp)/"c.db"),
                "VIDEO_ARTIFACT_ROOT":str(Path(tmp)/"video"),"HIGGSFIELD_MCP_TOKEN":"test-token","LIVE_AUDIO":"enabled"}), \
             patch("app.api.integration.preflight",return_value={"ready":True,"publication_enabled":False}), \
             patch("app.collection.service.BeautyCollection"), \
             patch("app.creative.service.BeautyCreative") as creative, \
             patch("app.video.service.HiggsfieldVideo") as video, \
             patch("app.video.service.HiggsfieldMcp"), \
             patch("app.video.teamf.WithModel"), \
             patch("app.api.integration.assemble"):
            build_workflow()
            kw=video.call_args.kwargs
            self.assertEqual((kw["voice"],kw["voice_engine"],kw["music"],kw["captions"],kw["approved_production"]),
                             (DEFAULT_VOICE,DEFAULT_ENGINE,False,True,True))   # 내레이션만, 배경음악 없음
            expected=Production(DEFAULT_VOICE,DEFAULT_ENGINE,False,True)
            self.assertEqual(creative.call_args.kwargs,{"production":expected,"credit_limit":55})   # 팀 합의 전체 한도. 예상은 50 + 0.32×5 = 51.6 → 52
            video.return_value.submit_video.assert_not_called()

    def test_cost_pending_preview_is_not_an_approval_and_detects_tampering(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"video.mp4"
            content=b"\x00\x00\x00\x18ftypisom"+b"local-test"
            path.write_bytes(content)
            video={"operation_id":"job:video:1","video_version":1,"status":"COMPLETED",
                   "artifact_ref":str(path),"video_sha256":hashlib.sha256(content).hexdigest()}
            state={"status":"MANUAL_REQUIRED","payload":{"error":"credit_usage_unverified",
                   "video_result":video,"video_request":{"operation_id":"job:video:1","video_version":1}}}
            self.assertEqual(cost_pending_file(state,tmp),path.resolve())
            self.assertNotIn("review",state)
            path.write_bytes(content+b"changed")
            with self.assertRaises(ValueError):
                cost_pending_file(state,tmp)
            state["payload"]["error"]="video_submission_uncertain"
            with self.assertRaises(FileNotFoundError):
                cost_pending_file(state,tmp)

    def test_disabled_publication_never_claims_success(self):
        publication=DisabledPublication()
        self.assertEqual(publication.storage_plan()["publication"],"disabled-video-test-only")
        with self.assertRaises(Exception):
            publication.upload_drive("one",None)


try:
    from streamlit.testing.v1 import AppTest
except ImportError:
    AppTest=None


@unittest.skipUnless(AppTest,"ui 선택 의존성 미설치")
class AsyncUiTest(unittest.TestCase):
    def test_pending_ticket_and_four_forms(self):
        import httpx
        from app.api.client import BeautyClient
        with patch.dict(os.environ,{"LOCAL_TRIGGER_TOKEN":"ui-trigger","LOCAL_APPROVER_TOKEN":"ui-approve",
                                    "LOCAL_APPROVER_ID":"ui-reviewer"}):
            flow=Workflow()
            try:
                with TestClient(create_app(flow,background=True)) as server:
                    def transport(req):
                        result=server.request(req.method,str(req.url),headers=dict(req.headers),content=req.content)
                        return httpx.Response(result.status_code,content=result.content,headers=dict(result.headers))
                    def client(base,trigger,approver):
                        return BeautyClient(base,trigger,approver,httpx.Client(transport=httpx.MockTransport(transport)))
                    with patch("app.api.client.BeautyClient",side_effect=client):
                        at=AppTest.from_file(str(Path(__file__).resolve().parents[1]/"ui/orchestration_app.py"),default_timeout=20).run()
                        def await_form(final=False):
                            for _ in range(100):
                                self.assertFalse(list(at.exception))
                                if final and any("최종 결과" in x.value for x in at.subheader):
                                    return
                                if not final and any(x.label=="처리" for x in at.selectbox):
                                    return
                                time.sleep(.01)
                                at.run()
                            self.fail("async UI did not show expected form/result")
                        next(b for b in at.button if b.label=="Mock 작업 생성").click().run()
                        await_form()
                        next(b for b in at.button if b.label=="검토 결과 제출").click().run()
                        await_form()
                        next(m for m in at.multiselect if m.label=="광고에 사용할 특징").set_value(["F001"])
                        next(m for m in at.multiselect if m.label.startswith("사용할 이미지")).set_value(["IMG001"])
                        next(b for b in at.button if b.label=="검토 결과 제출").click().run()
                        await_form()
                        next(b for b in at.button if b.label=="검토 결과 제출").click().run()
                        await_form()
                        next(b for b in at.button if b.label=="검토 결과 제출").click().run()
                        await_form(final=True)
                        self.assertEqual(flow.list_jobs()[0]["status"],"SUCCEEDED")
            finally:
                flow.close()
