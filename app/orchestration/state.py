"""Graph state는 checkpoint에 JSON-safe dict로 보존된다."""
from typing import TypedDict, Any
class WorkflowState(TypedDict,total=False):
    job_id: str
    input: dict
    status: str
    products: list[dict]
    selected_product: dict | None
    analysis: dict | None
    verified_features: list[dict]
    verified_images: list[dict]
    script: dict | None
    script_version: int
    approved_script: dict | None
    video_request: dict | None
    video_result: dict | None
    video_version: int
    video_history: list[dict]
    review: dict | None
    review_seq: int
    decision: dict | None
    last_decision: dict | None
    feedback: str
    reselect_count: int
    analysis_count: int
    script_revision_count: int
    poll_count: int
    poll_started_at: float
    credit_usage_basis: str
    recovery: list[dict]
    publication: dict
    final_result: dict
    error: str
