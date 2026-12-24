"""검증 함수. 의미/진실 여부는 사람의 별도 검토가 필요하다."""
import hashlib
import json
from pydantic import BaseModel
from .schemas import (
    AdScript, ApprovedScript, ApprovalRecord, Candidate, ReviewRequest,
    VerifiedFeature, VerifiedImage,
)

def content_hash(value: BaseModel | dict | list) -> str:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

def validate_review(request: ReviewRequest, *, review_id: str, stage: str, target_hash: str) -> None:
    if (request.review_id, request.stage, request.target_hash) != (review_id, stage, target_hash):
        raise ValueError("검토 단계 또는 대상 변경: 재조회 및 재승인 필요")

def candidate_hash(candidates: list[Candidate]) -> str:
    return content_hash([c.model_dump(mode="json") for c in candidates])

def verify_analysis_selection(candidates: list[Candidate], request: ReviewRequest,
                              record: ApprovalRecord) -> tuple[list[VerifiedFeature], list[VerifiedImage]]:
    """HITL2에서 사람이 고른 특징과 이미지만 확정한다."""
    if request.stage != "analysis" or request.action != "approve":
        raise ValueError("분석 승인 필요")
    if (request.review_id, request.request_id, request.stage, request.action, request.target_hash) != (
        record.review_id, record.request_id, record.stage, record.action, record.target_hash
    ):
        raise ValueError("분석 승인 기록 불일치")
    matching = [c for c in candidates if c.detail.product.product_id == request.product_id]
    if len(matching) != 1 or request.target_hash != candidate_hash(matching):
        raise ValueError("분석 대상 상품 또는 스냅샷 불일치")
    candidate = matching[0]
    feature_lookup = {f.feature_id: f for f in candidate.features}
    if len(set(request.feature_ids)) != len(request.feature_ids) or not set(request.feature_ids) <= feature_lookup.keys():
        raise ValueError("존재하지 않는 특징 ID")
    image_lookup = {i.image_id: i for i in candidate.detail.images}
    if len(set(request.image_ids)) != len(request.image_ids) or not set(request.image_ids) <= image_lookup.keys():
        raise ValueError("존재하지 않는 이미지 ID")
    features = [VerifiedFeature(**feature_lookup[fid].model_dump(), approval_id=record.approval_id,
                                approved_by=record.actor_id, approved_at=record.created_at)
                for fid in request.feature_ids]
    images = [VerifiedImage(**image_lookup[iid].model_dump(), approval_id=record.approval_id,
                            approved_by=record.actor_id, approved_at=record.created_at)
              for iid in request.image_ids]
    return features, images

def validate_script_features(script: AdScript, verified: list[VerifiedFeature]) -> None:
    available = {f.feature_id for f in verified if f.product_id == script.product_id}
    if not set(script.used_feature_ids) <= available:
        raise ValueError("미승인 특징 사용")
    # 이 검사는 ID 연결만 확인한다. 대본/콘티/영상의 문장 자체는 HITL에서 별도 확인해야 한다.

def validate_script_images(script: AdScript, verified: list[VerifiedImage]) -> None:
    allowed = {i.image_url for i in verified if i.product_id == script.product_id}
    if script.reference_image_url is not None and script.reference_image_url not in allowed:
        raise ValueError("미승인 참조 이미지 사용")

def validate_approved_script(approved: ApprovedScript, job_id: str) -> None:
    record = approved.approval
    if (record.stage, record.action, record.job_id) != ("script", "approve", job_id):
        raise ValueError("해당 작업의 대본 승인 필요")
    if record.target_hash != content_hash(approved.script):
        raise ValueError("대본/콘티/프롬프트/규격 변경: 재승인 필요")

def row_key(job_id: str, product_id: str) -> str:
    return f"{job_id}:{product_id}"

def video_operation_id(job_id: str, video_version: int) -> str:
    # 매번 새 UUID를 만들지 않고 동일 제작 시도에서는 동일한 ID를 재사용.
    return f"{job_id}:video:{video_version}"
