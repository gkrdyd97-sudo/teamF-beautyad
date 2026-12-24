import unittest
from pydantic import ValidationError
from app.collection.mock import MockCollection
from app.creative.mock import MockCreative
from app.orchestration.workflow import Workflow
from app.shared.schemas import ReviewRequest, AdScript
from app.shared.contracts import content_hash

class WrongClaimCreative(MockCreative):
    def generate_script(self,*args,**kwargs):
        return super().generate_script(*args,**kwargs).model_copy(update={"used_feature_ids":["NOT_APPROVED"]})

class OverBudgetCreative(MockCreative):
    def generate_script(self,*args,**kwargs):
        return super().generate_script(*args,**kwargs).model_copy(update={"estimated_credits":500,"credit_limit":2})

class ContractTest(unittest.TestCase):
    def test_product_aware_timestamp_and_distinct_source(self):
        products=MockCollection().collect_products("coupang","https://example.com",20)
        self.assertTrue(all(p.collected_at.tzinfo and p.source=="coupang" for p in products))
    def test_unapproved_feature_and_budget_block_video(self):
        for impl in [WrongClaimCreative(),OverBudgetCreative()]:
            with self.subTest(impl=type(impl).__name__):
                w=Workflow(creative=impl)
                try:
                    s=w.start("contract","oliveyoung","https://example.com")
                    for extra in [{"product_id":"MOCK-P001"},{"product_id":"MOCK-P001","feature_ids":["F001"],"image_ids":["IMG001"]}]:
                        r=s["review"]
                        s=w.review(s["job_id"],ReviewRequest(request_id="c-"+r["review_id"],review_id=r["review_id"],
                          stage=r["stage"],target_hash=r["target_hash"],action="approve",**extra),"tester")
                    self.assertEqual(s["status"],"FAILED")
                    self.assertEqual(w.store.operations(s["job_id"]),[])
                finally: w.close()
    def test_analysis_approval_requires_selected_images(self):
        with self.assertRaises(ValidationError):
            ReviewRequest(request_id="r",review_id="x",stage="analysis",target_hash="0"*64,
                           action="approve",product_id="P",feature_ids=["F"])
    def test_content_hash_canonical_dict(self):
        self.assertEqual(content_hash({"a":1,"b":2}),content_hash({"b":2,"a":1}))
        self.assertNotEqual(content_hash({"a":1}),content_hash({"a":2}))
