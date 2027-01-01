from app.shared.schemas import ReviewRequest


def request(snapshot, action="approve", **extra):
    r=snapshot["review"]
    if action=="approve" and r["stage"]=="product":
        extra.setdefault("product_id",snapshot["payload"]["products"][0]["product_id"])
    if action=="approve" and r["stage"]=="analysis":
        a=snapshot["payload"]["analysis"]
        extra={"product_id":a["detail"]["product"]["product_id"],
               "feature_ids":[f["feature_id"] for f in a["features"]],
               "image_ids":[i["image_id"] for i in a["detail"]["images"]],**extra}
    return ReviewRequest(request_id="c-"+r["review_id"],review_id=r["review_id"],stage=r["stage"],
                         target_hash=r["target_hash"],action=action,**extra)


def advance(workflow, snapshot, count=1):
    for _ in range(count): snapshot=workflow.review(snapshot["job_id"],request(snapshot),"c-test")
    return snapshot
