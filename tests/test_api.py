import unittest,os
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.api.app import create_app
from app.orchestration.workflow import Workflow

class ApiTest(unittest.TestCase):
    def setUp(self):
        p=patch.dict(os.environ,{"LOCAL_TRIGGER_TOKEN":"trigger-test","LOCAL_APPROVER_TOKEN":"approve-test","LOCAL_APPROVER_ID":"tester"})
        p.start();self.addCleanup(p.stop)
        self.w=Workflow(); self.addCleanup(self.w.close)
        self.client=TestClient(create_app(self.w));self.addCleanup(self.client.close)
        self.trigger={"Authorization":"Bearer trigger-test"}
        self.approver={"Authorization":"Bearer approve-test"}

    def test_http_auth_live_block_and_t5_unauthorized(self):
        body={"request_id":"http","source":"oliveyoung"}
        self.assertEqual(self.client.post("/jobs",json=body).status_code,401)
        self.assertEqual(self.client.post("/jobs",json=body|{"mode":"live"},headers=self.trigger).status_code,422)
        res=self.client.post("/jobs",json=body,headers=self.trigger)
        self.assertEqual(res.status_code,202,res.text)
        s=res.json(); r=s["review"]; jid=s["job_id"]
        decision={k:r[k] for k in ("review_id","stage","target_hash")}|{"request_id":"approve1","action":"approve","product_id":"MOCK-P001"}
        self.assertEqual(self.client.post(f"/jobs/{jid}/review",json=decision,headers=self.trigger).status_code,403)
        self.assertEqual(self.client.post(f"/jobs/{jid}/review",json=decision|{"actor_id":"fake"},headers=self.approver).status_code,422)
        self.assertEqual(self.client.get(f"/jobs/{jid}",headers=self.approver).json()["status"],"WAITING_SELECTION")
        res=self.client.post(f"/jobs/{jid}/review",json=decision,headers=self.approver)
        self.assertEqual(res.status_code,202,res.text)
        self.assertEqual(res.json()["status"],"WAITING_ANALYSIS")
        self.assertEqual(self.client.get("/jobs/fake",headers=self.approver).status_code,404)
