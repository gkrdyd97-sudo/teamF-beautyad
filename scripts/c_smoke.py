"""로컬 MOCK ONLY API smoke test. 기본 주소: localhost:8000. 외부 서비스 호출 금지."""
import argparse
import os
from urllib.parse import urlsplit
from uuid import uuid4
import httpx


def run(base_url, trigger, approver):
    if urlsplit(base_url).hostname not in ("localhost","127.0.0.1","api"):
        raise ValueError("로컬 테스트 API 주소만 허용")
    with httpx.Client(base_url=base_url,timeout=60,follow_redirects=False) as client:
        health=client.get("/health");health.raise_for_status()
        if health.json().get("mode")!="mock": raise ValueError("Mock API만 자동 시연 가능")
        def call(method,path,body=None,token=approver):
            response=client.request(method,path,json=body,headers={"Authorization":f"Bearer {token}"})
            response.raise_for_status()
            return response.json()
        # 누적 중복 제거로 재시연 시 신규 없음이 될 수 있으므로 전용 테스트 DB 사용.
        body={"request_id":"smoke-"+uuid4().hex,"source":"oliveyoung","mode":"mock"}
        snapshot=call("POST","/jobs",body,trigger)
        if snapshot["status"]=="NO_NEW_PRODUCTS":
            print("NO_NEW_PRODUCTS: 누적 중복 제거 정상. 전체 시연은 새 테스트 DB에서 실행하세요.")
            return snapshot
        job_id=snapshot["job_id"]
        assert call("POST","/jobs",body,trigger)["job_id"]==job_id
        stages=[]
        while snapshot.get("review"):
            review=snapshot["review"]
            stage=review["stage"];stages.append(stage)
            request={k:review[k] for k in ("stage","review_id","target_hash")}|{"request_id":"smoke-"+review["review_id"],"action":"approve"}
            if stage=="product": request["product_id"]=snapshot["payload"]["products"][0]["product_id"]
            elif stage=="analysis":
                analysis=snapshot["payload"]["analysis"]
                request|={"product_id":analysis["detail"]["product"]["product_id"],
                          "feature_ids":[f["feature_id"] for f in analysis["features"]],
                          "image_ids":[i["image_id"] for i in analysis["detail"]["images"]]}
            snapshot=call("POST",f"/jobs/{job_id}/review",request)
            assert call("POST",f"/jobs/{job_id}/review",request)==snapshot
        assert stages==["product","analysis","script","video"],stages
        assert snapshot["status"]=="SUCCEEDED",snapshot["status"]
        assert call("GET",f"/jobs/{job_id}/result")==snapshot["payload"]["final_result"]
        print("PASS: product → analysis → script → video → SUCCEEDED (MOCK ONLY)")
        print("PASS: trigger replay / decision replay / final result lookup")
        return snapshot


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url",default="http://127.0.0.1:8000")
    args=parser.parse_args()
    run(args.base_url,os.environ["LOCAL_TRIGGER_TOKEN"],os.environ["LOCAL_APPROVER_TOKEN"])
