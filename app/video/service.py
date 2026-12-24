"""B 담당 작업 파일. 비용 승인 이후 제출/조회만 담당. 최종 저장은 C."""
class HiggsfieldVideo:
    def submit_video(self, request):
        raise NotImplementedError("B: Higgsfield 생성 요청, operation_id 및 결과 ID 관리")
    def get_video_status(self, operation_id, provider_task_id, video_version):
        raise NotImplementedError("B: 기존 영상 요청 상태 조회")
