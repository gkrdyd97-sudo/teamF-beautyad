"""Explicit no-publication policy for paid video tests; never a Mock success."""
from .errors import ConfirmedNoWrite


class DisabledPublication:
    external = True

    def storage_plan(self):
        return {"publication": "disabled-video-test-only"}

    def upload_drive(self, operation_id, video):
        raise ConfirmedNoWrite("외부 게시 비활성화")

    def write_sheet(self, operation_id, data):
        raise ConfirmedNoWrite("외부 게시 비활성화")

    def notify_slack(self, operation_id, data):
        raise ConfirmedNoWrite("외부 게시 비활성화")

    def verify_drive(self, operation_id):
        return None

    def verify_sheet(self, operation_id):
        return None

    def verify_slack(self, operation_id):
        return None

    def compensate(self, operation_id):
        raise ConfirmedNoWrite("게시하지 않은 객체는 보상하지 않음")
