"""C 담당 외부 연동 Mock. SQLite에 가상 객체만 저장."""
class MockPublication:
    def __init__(self, store): self.store=store
    def upload_drive(self, operation_id, video):
        return self.store.put_mock(operation_id,"drive",{"file_id":"mock-"+operation_id,
             "url":"https://example.com/mock/"+operation_id,"video_sha256":video.video_sha256})
    def verify_drive(self, operation_id): return self.store.get_mock(operation_id)
    def write_sheet(self, operation_id, data):
        return self.store.put_mock(operation_id,"sheets",{"row_key":operation_id,**data})
    def verify_sheet(self, operation_id): return self.store.get_mock(operation_id)
    def notify_slack(self, operation_id, data):
        return self.store.put_mock(operation_id,"slack",{"message_id":"mock-"+operation_id,**data})
    def verify_slack(self, operation_id): return self.store.get_mock(operation_id)
    def compensate(self, operation_id): return self.store.delete_mock(operation_id)
