"""3인 팀 공통 계약 v0.3. 변경 전 C 담당자와 합의."""
from datetime import datetime
from enum import Enum
from typing import Literal, Self
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, AwareDatetime, model_validator

class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")

class JobStatus(str, Enum):
    COLLECTING = "COLLECTING"
    FILTERING = "FILTERING"
    WAITING_SELECTION = "WAITING_SELECTION"
    WAITING_ANALYSIS = "WAITING_ANALYSIS"
    SCRIPT_GENERATING = "SCRIPT_GENERATING"
    WAITING_SCRIPT_APPROVAL = "WAITING_SCRIPT_APPROVAL"
    VIDEO_SUBMITTING = "VIDEO_SUBMITTING"
    VIDEO_PROCESSING = "VIDEO_PROCESSING"
    WAITING_VIDEO_APPROVAL = "WAITING_VIDEO_APPROVAL"
    SAVING = "SAVING"
    RECOVERING = "RECOVERING"
    SUCCEEDED = "SUCCEEDED"
    REJECTED = "REJECTED"
    NO_NEW_PRODUCTS = "NO_NEW_PRODUCTS"
    COMPENSATED = "COMPENSATED"
    FAILED = "FAILED"
    MANUAL_REQUIRED = "MANUAL_REQUIRED"

class Product(Model):
    source: Literal["oliveyoung", "coupang"]
    product_id: str = Field(min_length=1)
    rank: int = Field(ge=1)
    name: str = Field(min_length=1)
    price_krw: int | None = Field(default=None, ge=0)
    product_url: HttpUrl
    image_url: HttpUrl | None = None
    source_url: HttpUrl
    collected_at: AwareDatetime
    option_label: str | None = None

class ProductImage(Model):
    """상품 상세에서 사람이 선택할 수 있는 이미지 자산."""
    image_id: str = Field(min_length=1)
    product_id: str = Field(min_length=1)
    image_url: HttpUrl
    evidence_ids: list[str] = Field(default_factory=list)

class Evidence(Model):
    evidence_id: str
    source_url: HttpUrl
    source_type: Literal["text", "image", "manual"]
    excerpt: str = Field(min_length=1)
    locator: str = Field(min_length=1)
    captured_at: AwareDatetime
    asset_ref: str | None = None

class ProductDetail(Model):
    product: Product
    evidence: list[Evidence] = Field(default_factory=list)
    images: list[ProductImage] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_evidence(self) -> Self:
        if len({e.evidence_id for e in self.evidence}) != len(self.evidence):
            raise ValueError("evidence_id 중복")
        evidence_ids = {e.evidence_id for e in self.evidence}
        image_ids = set()
        for image in self.images:
            if image.image_id in image_ids:
                raise ValueError("image_id 중복")
            image_ids.add(image.image_id)
            if image.product_id != self.product.product_id:
                raise ValueError("서로 다른 상품의 이미지 혼입")
            if not set(image.evidence_ids) <= evidence_ids:
                raise ValueError("이미지에 연결된 근거 ID가 존재하지 않음")
        return self

class ExtractedFeature(Model):
    feature_id: str
    product_id: str
    claim: str = Field(min_length=1)
    evidence_ids: list[str] = Field(min_length=1)

class Candidate(Model):
    detail: ProductDetail
    features: list[ExtractedFeature] = Field(min_length=1)
    ad_fit_score: float = Field(ge=0, le=100)
    reason: str

    @model_validator(mode="after")
    def check_links(self) -> Self:
        evidence_ids = {e.evidence_id for e in self.detail.evidence}
        ids = set()
        for f in self.features:
            if f.feature_id in ids:
                raise ValueError("feature_id 중복")
            ids.add(f.feature_id)
            if f.product_id != self.detail.product.product_id:
                raise ValueError("서로 다른 상품의 특징 혼입")
            if not set(f.evidence_ids) <= evidence_ids:
                raise ValueError("존재하지 않는 근거 ID")
        return self

class VerifiedFeature(ExtractedFeature):
    approval_id: str
    approved_by: str
    approved_at: datetime

class VerifiedImage(Model):
    image_id: str
    product_id: str
    image_url: HttpUrl
    evidence_ids: list[str] = Field(default_factory=list)
    approval_id: str
    approved_by: str
    approved_at: datetime

class Scene(Model):
    seconds: int = Field(gt=0)
    description: str
    video_prompt: str

class AdScript(Model):
    product_id: str
    version: int = Field(ge=1)
    target: str
    hook: str
    script: str
    used_feature_ids: list[str] = Field(min_length=1)
    scenes: list[Scene] = Field(min_length=1)
    video_prompt: str
    duration_seconds: int = Field(gt=0)
    aspect_ratio: str
    reference_image_url: HttpUrl | None = None
    provider_model: str | None = None
    cost_limit_krw: int | None = Field(default=None, ge=0)
    estimated_credits: int = Field(ge=0)
    credit_limit: int = Field(ge=0)

    @model_validator(mode="after")
    def check_duration(self) -> Self:
        if self.estimated_credits > self.credit_limit:
            raise ValueError("예상 크레딧이 승인 한도를 초과")
        if sum(s.seconds for s in self.scenes) != self.duration_seconds:
            raise ValueError("콘티 길이 합계 불일치")
        return self

class ReviewRequest(Model):
    request_id: str = Field(min_length=1)
    review_id: str = Field(min_length=1)
    stage: Literal["product", "analysis", "script", "video"]
    target_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    action: Literal["approve", "revise", "reselect", "reanalyze", "cancel"]
    product_id: str | None = None
    feature_ids: list[str] = Field(default_factory=list)
    image_ids: list[str] = Field(default_factory=list)
    feedback: str | None = None

    @model_validator(mode="after")
    def check_action(self) -> Self:
        if self.stage == "product":
            if self.action == "revise":
                raise ValueError("상품 단계는 reselect 사용")
            if self.action not in ("approve", "reselect", "cancel"):
                raise ValueError("상품 단계에서는 approve/reselect/cancel만 사용")
            if self.action == "approve" and not self.product_id:
                raise ValueError("상품 ID 필요")
            if self.image_ids:
                raise ValueError("이미지 선택은 analysis 단계에서 수행")
        elif self.stage == "analysis":
            if self.action == "approve" and (not self.product_id or not self.feature_ids or not self.image_ids):
                raise ValueError("분석 승인에는 상품 및 특징·이미지 ID 필요")
            if self.action == "reanalyze" and not (self.feedback or "").strip():
                raise ValueError("재분석 사유 필요")
            if self.action not in ("approve", "reanalyze", "reselect", "cancel"):
                raise ValueError("분석 단계에서는 approve/reanalyze/reselect/cancel만 사용")
            if self.action in ("reanalyze", "reselect") and (self.product_id or self.feature_ids or self.image_ids):
                raise ValueError("재분석 요청에는 선택 ID를 넣지 않음")
        elif self.action == "reselect" or self.product_id is not None or self.feature_ids or self.image_ids:
            raise ValueError("상품 선택은 1차 HITL에서만 가능")
        if self.stage in ("script", "video") and self.action not in ("approve", "revise", "cancel"):
            raise ValueError("대본/영상 단계에서는 approve/revise/cancel만 사용")
        if self.stage == "product" and self.feature_ids:
            raise ValueError("특징 ID를 상품 제외 ID로 사용할 수 없음")
        if self.action == "cancel" and (self.product_id or self.feature_ids or self.image_ids):
            raise ValueError("취소 요청에는 선택 ID를 넣지 않음")
        if self.action == "revise" and not (self.feedback or "").strip():
            raise ValueError("수정 피드백 필요")
        return self

class ApprovalRecord(Model):
    approval_id: str
    job_id: str
    review_id: str
    request_id: str
    stage: Literal["product", "analysis", "script", "video"]
    action: Literal["approve", "revise", "reselect", "reanalyze", "cancel"]
    target_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    actor_id: str  # 인증된 서버가 채움. 클라이언트 입력 금지.
    created_at: datetime

class ApprovedScript(Model):
    script: AdScript
    approval: ApprovalRecord

class VideoRequest(Model):
    job_id: str
    operation_id: str
    video_version: int = Field(ge=1)
    approved_script: ApprovedScript
    verified_features: list[VerifiedFeature] = Field(min_length=1)
    verified_images: list[VerifiedImage] = Field(min_length=1)
    reference_image_url: HttpUrl | None = None

    @model_validator(mode="after")
    def check_image(self) -> Self:
        script = self.approved_script.script
        approval = self.approved_script.approval
        if approval.job_id != self.job_id or approval.action != "approve" or approval.stage != "script":
            raise ValueError("해당 작업의 HITL3 승인 필요")
        if self.reference_image_url != script.reference_image_url:
            raise ValueError("승인된 참조 이미지와 불일치")
        if any(f.product_id != script.product_id for f in self.verified_features) or any(i.product_id != script.product_id for i in self.verified_images):
            raise ValueError("검증 자산 상품 불일치")
        if not set(script.used_feature_ids) <= {f.feature_id for f in self.verified_features}:
            raise ValueError("미승인 특징 사용")
        if self.reference_image_url not in {i.image_url for i in self.verified_images}:
            raise ValueError("미승인 이미지 사용")
        return self

class VideoResult(Model):
    operation_id: str
    video_version: int = Field(ge=1)
    provider_task_id: str | None = None
    status: Literal["PROCESSING", "COMPLETED", "FAILED", "UNKNOWN"]
    artifact_ref: str | None = None  # 임시 파일의 내부 참조 (비공개)
    video_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    error_code: str | None = None
    used_credits: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def check_result(self) -> Self:
        if self.status in ("PROCESSING", "COMPLETED") and not self.provider_task_id:
            raise ValueError("외부 작업 ID 필요")
        if self.status == "COMPLETED" and not (self.artifact_ref and self.video_sha256):
            raise ValueError("완료 영상의 파일 참조 및 해시 필요")
        return self

class FinalResult(Model):
    job_id: str
    product_id: str
    script_version: int = Field(ge=1)
    video_version: int = Field(ge=1)
    drive_file_id: str
    drive_url: HttpUrl
    sheet_row_key: str
    slack_message_id: str
    used_credits: int | None = Field(default=None, ge=0)
