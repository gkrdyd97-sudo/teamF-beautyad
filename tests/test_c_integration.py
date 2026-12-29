import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from fastapi.testclient import TestClient
from langgraph.types import Command

from app.api.app import create_app
from app.collection.mock import MockCollection
from app.creative.mock import MockCreative
from app.video.mock import MockVideo
from app.integrations.errors import ConfirmedNoWrite
from app.integrations.mock import MockPublication
from app.orchestration.workflow import Workflow
from app.shared.schemas import ApprovalRecord
from datetime import datetime, timezone
from tests.c_helpers import request, advance
from app.orchestration.integration import contract_preflight, assemble


class MissingAnalysis(MockCollection):
    def analyze_product(self,*args,**kwargs): raise ValueError("자료 부족")


class IntegrationTest(unittest.TestCase):
    def flow(self,**kwargs):
        w=Workflow(**kwargs)
        self.addCleanup(w.close)
        return w

    def start(self,w): return w.start("c-start","oliveyoung","https://example.com")

    def test_missing_analysis_can_reanalyze_or_reselect(self):
        w=self.flow(collection=MissingAnalysis())
        s=advance(w,self.start(w))
        self.assertEqual(s["status"],"WAITING_ANALYSIS")
        self.assertTrue(s["review"]["target"]["analysis_unavailable"])
        s=w.review(s["job_id"],request(s,"reanalyze",feedback="근거 보완"),"c-test")
        self.assertEqual(s["status"],"WAITING_ANALYSIS")
        s=w.review(s["job_id"],request(s,"reselect"),"c-test")
        self.assertEqual(s["status"],"WAITING_SELECTION")

    def test_reconcile_after_checkpoint_advanced_before_receipt(self):
        w=self.flow()
        s=self.start(w)
        r=request(s)
        with patch.object(w.store,"complete_decision",side_effect=OSError("crash before receipt")):
            out=w.review(s["job_id"],r,"c-test")
        self.assertEqual(out["status"],"MANUAL_REQUIRED")
        recovered=w.reconcile(s["job_id"],"operator")
        self.assertEqual(recovered["status"],"WAITING_ANALYSIS")
        self.assertEqual(w.review(s["job_id"],r,"c-test"),recovered)
        self.assertEqual(w.reconcile(s["job_id"],"operator"),recovered)

    def test_reconcile_before_resume_uses_recorded_actor(self):
        w=self.flow()
        s=self.start(w)
        r=request(s)
        record=ApprovalRecord(approval_id="a-c",job_id=s["job_id"],review_id=r.review_id,request_id=r.request_id,
            stage=r.stage,action=r.action,target_hash=r.target_hash,actor_id="original-user",created_at=datetime.now(timezone.utc))
        w.store.claim_decision(r.request_id,r.review_id,s["job_id"],"original-user",r.model_dump(mode="json"),record.model_dump(mode="json"))
        self.assertEqual(w.reconcile(s["job_id"],"operator")["status"],"WAITING_ANALYSIS")
        self.assertEqual(json.loads(w.store.decision(r.request_id)["record"])["actor_id"],"original-user")

    def test_cancel_replay_and_source_cumulative_dedup(self):
        w=self.flow()
        s=self.start(w)
        cancelled=w.cancel(s["job_id"],"cancel-1","c-test","취소")
        self.assertEqual(cancelled["status"],"REJECTED")
        self.assertEqual(w.cancel(s["job_id"],"cancel-1","c-test","취소"),cancelled)
        self.assertEqual(w.start("next","oliveyoung","https://example.com")["status"],"NO_NEW_PRODUCTS")
        self.assertEqual(w.start("other","coupang","https://example.com")["status"],"WAITING_SELECTION")

    def test_atomic_claim_cannot_be_taken_twice(self):
        w=self.flow()
        s=self.start(w)
        self.assertTrue(w.store.claim_operation("op-c",s["job_id"],"video",{}))
        self.assertFalse(w.store.claim_operation("op-c",s["job_id"],"video",{}))

    def test_service_preflight_does_not_execute_services(self):
        w=self.flow()
        self.assertTrue(contract_preflight(MockCollection(),MockCreative(),MockVideo(),MockPublication(w.store)))
        class WrongCreative:
            def generate_script(self,product,features): raise AssertionError("실행하면 안 됨")
        with self.assertRaises(TypeError):
            contract_preflight(MockCollection(),WrongCreative(),MockVideo(),MockPublication(w.store))
        with self.assertRaises(ValueError):
            assemble(collection=MockCollection(),creative=MockCreative(),video=MockVideo(),
                     publication=MockPublication(w.store),authorization="not-approved")

    def test_poll_deadline(self):
        w=self.flow(poll_deadline=0)
        s=advance(w,self.start(w),3)
        self.assertEqual(s["status"],"MANUAL_REQUIRED")
        self.assertEqual(s["payload"]["error"],"video_poll_deadline")

    def test_confirmed_slack_failure_compensates_sheet_then_drive(self):
        w=self.flow()
        publication=MockPublication(w.store)
        order=[]
        def fail(*args): raise ConfirmedNoWrite("confirmed no message")
        publication.notify_slack=fail
        original=publication.compensate
        def compensate(oid):
            order.append(oid.split(":")[-2])
            return original(oid)
        publication.compensate=compensate
        from app.orchestration.graph import build_graph
        w.graph=build_graph(w.store,MockCollection(),MockCreative(),MockVideo(),publication,w.checkpointer)
        s=advance(w,self.start(w),4)
        self.assertEqual(s["status"],"COMPENSATED")
        self.assertEqual(order,["sheets","drive"])

    def test_file_store_two_instances_same_event(self):
        with TemporaryDirectory() as tmp:
            a=Workflow(str(Path(tmp)/"b.db"),str(Path(tmp)/"c.db"))
            b=Workflow(str(Path(tmp)/"b.db"),str(Path(tmp)/"c.db"))
            try:
                from concurrent.futures import ThreadPoolExecutor
                with ThreadPoolExecutor(2) as pool:
                    snapshots=list(pool.map(lambda w:self.start(w),(a,b)))
                self.assertEqual(snapshots[0]["job_id"],snapshots[1]["job_id"])
                self.assertEqual(len(a.list_jobs()),1)
            finally: a.close(); b.close()

    def test_failed_sheet_compensation_preserves_referenced_drive(self):
        w=self.flow()
        publication=MockPublication(w.store)
        order=[]
        def fail(*args): raise ConfirmedNoWrite("confirmed slack denial")
        publication.notify_slack=fail
        def refuse(oid): order.append(oid); return False
        publication.compensate=refuse
        from app.orchestration.graph import build_graph
        w.graph=build_graph(w.store,MockCollection(),MockCreative(),MockVideo(),publication,w.checkpointer)
        s=advance(w,self.start(w),4)
        self.assertEqual(s["status"],"MANUAL_REQUIRED")
        self.assertEqual(len(order),1)
        self.assertIn(":sheets:",order[0])
        self.assertIsNotNone(w.store.get_mock(s["job_id"]+":drive:1"))
        self.assertEqual({r["kind"] for r in s["payload"]["recovery"]},{"sheets","drive"})


class ApiIntegrationTest(unittest.TestCase):
    def setUp(self):
        patcher=patch.dict(os.environ,{"LOCAL_TRIGGER_TOKEN":"c-trigger","LOCAL_APPROVER_TOKEN":"c-approve","LOCAL_APPROVER_ID":"c-test"})
        patcher.start();self.addCleanup(patcher.stop)
        self.w=Workflow();self.addCleanup(self.w.close)
        self.client=TestClient(create_app(self.w));self.addCleanup(self.client.close)
        self.headers={"Authorization":"Bearer c-approve"}
        self.trigger={"Authorization":"Bearer c-trigger"}

    def test_docs_bearer_and_job_list(self):
        schema=self.client.get("/openapi.json").json()
        self.assertEqual(schema["components"]["securitySchemes"]["BearerAuth"]["scheme"],"bearer")
        self.assertEqual(self.client.get("/docs").status_code,200)
        self.assertEqual(self.client.get("/jobs").status_code,401)
        self.assertEqual(self.client.get("/jobs",headers=self.headers).json(),{"jobs":[]})

    def test_cancel_endpoint_replay_and_trigger_forbidden(self):
        s=self.client.post("/jobs",json={"request_id":"api-c","source":"oliveyoung"},headers=self.trigger).json()
        path=f"/jobs/{s['job_id']}/cancel"
        body={"request_id":"cancel-api","reason":"검토 취소"}
        self.assertEqual(self.client.post(path,json=body,headers=self.trigger).status_code,403)
        one=self.client.post(path,json=body,headers=self.headers)
        self.assertEqual(one.status_code,202)
        self.assertEqual(one.json()["status"],"REJECTED")
        self.assertEqual(self.client.post(path,json=body,headers=self.headers).json(),one.json())

    def test_new_routes_missing_resources(self):
        self.assertEqual(self.client.post("/jobs/missing/reconcile",headers=self.headers).status_code,404)
        self.assertEqual(self.client.get("/jobs/missing/review/video",headers=self.headers).status_code,404)
        self.assertEqual(self.client.get("/jobs/missing/review/quality",headers=self.headers).status_code,404)
