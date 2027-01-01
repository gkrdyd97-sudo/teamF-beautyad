"""팀원 서비스 병합 후 사용하는 명시적 조립 함수. 기존 Workflow/graph 재사용."""
import inspect
from .workflow import Workflow


def contract_preflight(collection, creative, video, publication):
    """서비스를 실행하지 않고 현재 Protocol의 함수 인자 호환성만 검사한다."""
    marker=object()
    calls=[(collection,"collect_products",("oliveyoung","https://example.com",20),{}),
           (collection,"analyze_product",(marker,),{"feedback":""}),
           (creative,"generate_script",(marker,[]),{"verified_images":[],"version":1,"feedback":"","previous":None}),
           (video,"submit_video",(marker,),{}),
           (video,"get_video_status",("job:video:1","task",1),{})]
    for name in ("upload_drive","write_sheet","notify_slack"):
        calls.append((publication,name,("operation",marker),{}))
    for name in ("verify_drive","verify_sheet","verify_slack","compensate"):
        calls.append((publication,name,("operation",),{}))
    for service,name,args,kwargs in calls:
        method=getattr(service,name,None)
        if not callable(method): raise TypeError(f"서비스 함수 누락: {name}")
        try: inspect.signature(method).bind(*args,**kwargs)
        except TypeError: raise TypeError(f"공통 인터페이스 인자 불일치: {name}") from None
    return True


def assemble(*,collection,creative,video,publication,authorization,
             db_path="integration-workflow.db",checkpoint_path="integration-checkpoints.db",
             postgres_dsn=None,usage_basis="unverified",poll_interval=2,poll_deadline=600):
    if authorization!="approved-test-only":
        raise ValueError("실제 계정·비용·외부 쓰기에 대한 별도 승인 필요")
    contract_preflight(collection,creative,video,publication)
    kwargs=dict(collection=collection,creative=creative,video=video,publication=publication,mode="integration",
                usage_basis=usage_basis,poll_interval=poll_interval,poll_deadline=poll_deadline)
    if postgres_dsn: return Workflow.postgres(postgres_dsn,**kwargs)
    return Workflow(db_path,checkpoint_path,**kwargs)
