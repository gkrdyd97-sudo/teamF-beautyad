"""Mock demo: 실제 계정, 비용, 외부 변경 없음."""
import argparse,json
from app.orchestration.workflow import Workflow
from app.shared.schemas import ReviewRequest

def main():
    parser=argparse.ArgumentParser(description="TeamF 4 HITL mock demo")
    parser.add_argument("--interactive",action="store_true")
    parser.add_argument("--fault",default="none",choices=["none","bad_analysis","video_timeout","drive_timeout","sheets_fail","compensation_fail","slack_unknown"])
    args=parser.parse_args()
    w=Workflow()
    try:
        s=w.start("demo-schedule","oliveyoung","https://example.com/mock-ranking",fault=args.fault)
        while s["review"]:
            r=s["review"];stage=r["stage"]
            print(f"\n{s['status']} ({stage})")
            print(json.dumps(r["target"],ensure_ascii=False,indent=2))
            action="approve"
            if args.interactive:
                action=input("approve / cancel / (script,video: revise) / (analysis: reanalyze): ").strip() or "approve"
            extra={}
            if action=="approve" and stage=="product":
                default=s["payload"]["products"][0]["product_id"]
                extra["product_id"]=input(f"상품 ID [{default}]: ").strip() or default if args.interactive else default
            if action=="approve" and stage=="analysis":
                a=s["payload"]["analysis"]
                f=[x["feature_id"] for x in a["features"]]
                i=[x["image_id"] for x in a["detail"]["images"]]
                extra={"product_id":a["detail"]["product"]["product_id"],
                       "feature_ids":f,"image_ids":i}
                if args.interactive:
                    extra["feature_ids"]=(input(f"특징 ID 쉼표 구분 [{','.join(f)}]: ").strip() or ",".join(f)).split(",")
                    extra["image_ids"]=(input(f"이미지 ID 쉼표 구분 [{','.join(i)}]: ").strip() or ",".join(i)).split(",")
            if action in ("revise","reanalyze"):
                extra["feedback"]=input("수정 사유: ").strip() or "Mock 수정"
            req=ReviewRequest(request_id="demo-"+r["review_id"],review_id=r["review_id"],stage=stage,
                              target_hash=r["target_hash"],action=action,**extra)
            s=w.review(s["job_id"],req,"mock-demo-reviewer")
        print("\nFINAL:",s["status"])
        print("MODE: mock (실제 API 호출 없음)")
        print(json.dumps({"result":s["payload"].get("final_result"),"operations":w.store.operations(s["job_id"])},ensure_ascii=False,indent=2))
    finally: w.close()
if __name__=="__main__": main()
