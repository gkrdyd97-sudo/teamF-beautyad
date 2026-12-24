import unittest
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from pathlib import Path
from pydantic import ValidationError
from app.orchestration.workflow import Workflow
from app.shared.schemas import ReviewRequest
from app.collection.mock import MockCollection
from app.creative.mock import MockCreative

class TrackingCollection(MockCollection):
    def __init__(self): self.analyzed=[]
    def analyze_product(self, product, *, feedback=""):
        self.analyzed.append((product.product_id,feedback))
        return super().analyze_product(product,feedback=feedback)

class WorkflowTest(unittest.TestCase):
    def setUp(self):
        self.collection=TrackingCollection()
        self.w=Workflow(collection=self.collection)
        self.addCleanup(self.w.close)
    def begin(self, fault="none", source="oliveyoung", request_id="schedule-1"):
        return self.w.start(request_id,source,"https://example.com/ranking",fault=fault)
    def req(self,s, action="approve", **extra):
        review=s["review"]
        return ReviewRequest(request_id="req-"+review["review_id"],review_id=review["review_id"],stage=review["stage"],
                 target_hash=review["target_hash"],action=action,**extra)
    def decide(self,s,action="approve",**extra):
        if action=="approve" and s["review"]["stage"]=="product": extra.setdefault("product_id","MOCK-P001")
        if action=="approve" and s["review"]["stage"]=="analysis":
            extra={"product_id":"MOCK-P001","feature_ids":["F001"],"image_ids":["IMG001"],**extra}
        return self.w.review(s["job_id"],self.req(s,action,**extra),"tester")
    def to_video_review(self, fault="none"):
        s=self.begin(fault)
        for _ in range(3): s=self.decide(s)
        self.assertEqual(s["status"],"WAITING_VIDEO_APPROVAL")
        return s

    def test_t1_four_interrupts_only_selected_and_no_premature_writes(self):
        s=self.begin()
        self.assertEqual(s["status"],"WAITING_SELECTION")
        self.assertEqual(self.collection.analyzed,[])
        self.assertEqual(self.w.store.operations(s["job_id"]),[])
        s=self.decide(s)
        self.assertEqual(s["status"],"WAITING_ANALYSIS")
        self.assertEqual(self.collection.analyzed,[("MOCK-P001","")])
        s=self.decide(s)
        self.assertEqual(s["status"],"WAITING_SCRIPT_APPROVAL")
        self.assertEqual(self.w.store.operations(s["job_id"]),[])
        s=self.decide(s)
        self.assertEqual(s["status"],"WAITING_VIDEO_APPROVAL")
        self.assertEqual([o["kind"] for o in self.w.store.operations(s["job_id"])],["video"])
        s=self.decide(s)
        self.assertEqual(s["status"],"SUCCEEDED")
        self.assertEqual({o["kind"] for o in self.w.store.operations(s["job_id"])},{"video","drive","sheets","slack"})
        self.assertEqual(s["mode"],"mock")
        self.assertEqual(s["payload"]["final_result"]["used_credits"],2)

    def test_t2_early_reject(self):
        s=self.decide(self.begin(),"cancel")
        self.assertEqual(s["status"],"REJECTED")
        self.assertEqual(self.w.store.operations(s["job_id"]),[])
    def test_t2_late_reject_records_credits(self):
        s=self.decide(self.to_video_review(),"cancel")
        self.assertEqual(s["status"],"REJECTED")
        self.assertEqual(s["payload"]["video_history"][0]["used_credits"],2)
        self.assertEqual([o["kind"] for o in self.w.store.operations(s["job_id"])],["video"])
    def test_t3_bad_analysis(self):
        s=self.decide(self.begin("bad_analysis"))
        self.assertEqual(s["status"],"FAILED")
        self.assertEqual(self.w.store.operations(s["job_id"]),[])
    def test_t3_invalid_image_does_not_consume_review(self):
        s=self.decide(self.begin())
        with self.assertRaises(ValueError): self.decide(s,image_ids=["MISSING"])
        self.assertEqual(self.w.snapshot(s["job_id"])["review"],s["review"])
        self.assertEqual(self.decide(s)["status"],"WAITING_SCRIPT_APPROVAL")
    def test_t4_dedup_request_and_cumulative_product_db(self):
        s=self.begin()
        self.assertEqual(self.begin()["job_id"],s["job_id"])
        self.assertEqual(self.begin(request_id="schedule-2")["status"],"NO_NEW_PRODUCTS")
        self.assertEqual(self.begin(request_id="schedule-3",source="coupang")["status"],"WAITING_SELECTION")
    def test_t4_conflicting_request(self):
        self.begin()
        with self.assertRaises(ValueError): self.begin(source="coupang")
    def test_t5_same_approval_replay(self):
        s=self.begin()
        req=self.req(s,product_id="MOCK-P001")
        one=self.w.review(s["job_id"],req,"tester")
        two=self.w.review(s["job_id"],req,"tester")
        self.assertEqual(one,two)
        self.assertEqual(len(self.collection.analyzed),1)
        with self.assertRaises(ValueError): self.w.review(s["job_id"],req,"different")
    def test_t5_stale_hash(self):
        s=self.begin()
        req=self.req(s,product_id="MOCK-P001")
        with self.assertRaises(ValueError): self.w.review(s["job_id"],req.model_copy(update={"target_hash":"0"*64}),"tester")
        self.assertEqual(self.w.snapshot(s["job_id"])["status"],"WAITING_SELECTION")
    def test_t5_concurrent_same_approval(self):
        s=self.begin()
        req=self.req(s,product_id="MOCK-P001")
        with ThreadPoolExecutor(2) as pool:
            responses=list(pool.map(lambda _:self.w.review(s["job_id"],req,"tester"),range(2)))
        self.assertEqual(responses[0],responses[1])
        self.assertEqual(len(self.collection.analyzed),1)
    def test_t6_video_timeout_fail_closed(self):
        s=self.begin("video_timeout")
        for _ in range(3): s=self.decide(s)
        self.assertEqual(s["status"],"MANUAL_REQUIRED")
        self.assertEqual(len(self.w.store.operations(s["job_id"])),1)
        self.assertEqual(self.w.store.operations(s["job_id"])[0]["status"],"REQUESTED")
    def test_t6_drive_timeout_requery(self):
        s=self.decide(self.to_video_review("drive_timeout"))
        self.assertEqual(s["status"],"SUCCEEDED")
        logs=self.w.store.audits(s["job_id"])
        self.assertTrue(any(x["event_type"]=="DRIVE_RESPONSE_LOST" for x in logs))
        self.assertEqual(len([o for o in self.w.store.operations(s["job_id"]) if o["kind"]=="drive"]),1)
    def test_t7_partial_mock_compensation(self):
        s=self.decide(self.to_video_review("sheets_fail"))
        self.assertEqual(s["status"],"COMPENSATED")
        self.assertIsNone(self.w.store.get_mock(s["job_id"]+":drive:1"))
        self.assertIsNone(self.w.store.get_mock(s["job_id"]+":slack:1"))
    def test_t8_compensation_failure(self):
        s=self.decide(self.to_video_review("compensation_fail"))
        self.assertEqual(s["status"],"MANUAL_REQUIRED")
        self.assertIsNotNone(self.w.store.get_mock(s["job_id"]+":drive:1"))
        self.assertEqual(s["payload"]["error"],"drive_compensation_failed")
    def test_slack_unknown_does_not_delete_prior_results(self):
        s=self.decide(self.to_video_review("slack_unknown"))
        self.assertEqual(s["status"],"MANUAL_REQUIRED")
        self.assertIsNotNone(self.w.store.get_mock(s["job_id"]+":drive:1"))
        self.assertIsNotNone(self.w.store.get_mock(s["job_id"]+":sheets:1"))
    def test_reselect_filters_candidate(self):
        s=self.decide(self.begin(),"reselect",product_id="MOCK-P001")
        self.assertEqual([p["product_id"] for p in s["payload"]["products"]],["MOCK-P002"])
        with self.assertRaises(ValueError): self.decide(s)
        s=self.decide(s,product_id="MOCK-P002")
        self.assertEqual(s["payload"]["selected_product"]["product_id"],"MOCK-P002")
    def test_reanalysis_invokes_adapter_with_feedback(self):
        s=self.decide(self.begin())
        s=self.decide(s,"reanalyze",feedback="근거 확인")
        self.assertEqual(s["status"],"WAITING_ANALYSIS")
        self.assertEqual(self.collection.analyzed[-1],("MOCK-P001","근거 확인"))
    def test_h2_change_product_clears_analysis(self):
        s=self.decide(self.begin())
        s=self.decide(s,"reselect")
        self.assertEqual(s["status"],"WAITING_SELECTION")
        self.assertIsNone(s["payload"]["analysis"])
        self.assertEqual(s["payload"]["verified_features"],[])
    def test_h4_revision_goes_back_to_h3_and_new_video_id(self):
        s=self.to_video_review()
        first=s["payload"]["video_result"]["operation_id"]
        s=self.decide(s,"revise",feedback="콘티 수정")
        self.assertEqual(s["status"],"WAITING_SCRIPT_APPROVAL")
        self.assertIsNone(s["payload"]["approved_script"])
        self.assertEqual(len(self.w.store.operations(s["job_id"])),1)
        s=self.decide(s)
        self.assertEqual(s["status"],"WAITING_VIDEO_APPROVAL")
        self.assertNotEqual(s["payload"]["video_result"]["operation_id"],first)
        self.assertEqual(len(s["payload"]["video_history"]),2)
        s=self.decide(s,"revise",feedback="또 수정")
        self.assertEqual(s["status"],"MANUAL_REQUIRED")
    def test_pending_decision_fail_closed(self):
        s=self.begin()
        req=self.req(s,product_id="MOCK-P001")
        self.w.store.claim_decision(req.request_id,req.review_id,s["job_id"],"tester",req.model_dump(mode="json"),{})
        self.assertEqual(self.w.snapshot(s["job_id"])["status"],"MANUAL_REQUIRED")
        with self.assertRaises(ValueError): self.w.review(s["job_id"],req,"tester")

class RestartTest(unittest.TestCase):
    def test_checkpoint_survives_process_recreation(self):
        with TemporaryDirectory() as folder:
            db=str(Path(folder)/"business.db"); cp=str(Path(folder)/"checkpoint.db")
            w=Workflow(db,cp)
            try:
                s=w.start("restart","coupang","https://example.com")
                jid=s["job_id"]
            finally: w.close()
            w=Workflow(db,cp)
            try:
                self.assertEqual(w.snapshot(jid)["review"],s["review"])
                r=s["review"]
                next_s=w.review(jid,ReviewRequest(request_id="restart-approve",review_id=r["review_id"],stage=r["stage"],
                    target_hash=r["target_hash"],action="approve",product_id="MOCK-P001"),"tester")
                self.assertEqual(next_s["status"],"WAITING_ANALYSIS")
            finally: w.close()
