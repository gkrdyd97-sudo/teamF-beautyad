"""B 담당 영상 생성 Mock. 실제 비용/파일 생성 없음."""
import hashlib
from app.shared.schemas import VideoResult

class MockVideo:
    def submit_video(self, request):
        return VideoResult(operation_id=request.operation_id,video_version=request.video_version,
            provider_task_id="mock-"+request.operation_id,status="PROCESSING",used_credits=0)

    def get_video_status(self, operation_id, provider_task_id, video_version):
        return VideoResult(operation_id=operation_id,video_version=video_version,
            provider_task_id=provider_task_id,status="COMPLETED",used_credits=2,
            artifact_ref=f"mock://{operation_id}.mp4",
            video_sha256=hashlib.sha256(operation_id.encode()).hexdigest())
