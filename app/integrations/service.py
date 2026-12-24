"""C 담당 live 연동 자리. 기존 Mock과 동일 PublicationService 인터페이스로 작업.
실제 승인·목적지 설정·외부 ID 저장·재조회·보상 범위를 검증하기 전 연결하지 않는다.
"""
from app.shared.interfaces import PublicationService

class ExternalPublication:
    def upload_drive(self, operation_id, video): raise NotImplementedError("C: Drive 업로드")
    def verify_drive(self, operation_id): raise NotImplementedError("C: Drive 재조회")
    def write_sheet(self, operation_id, data): raise NotImplementedError("C: Sheets 기록")
    def verify_sheet(self, operation_id): raise NotImplementedError("C: Sheets 재조회")
    def notify_slack(self, operation_id, data): raise NotImplementedError("C: Slack 통지")
    def verify_slack(self, operation_id): raise NotImplementedError("C: Slack 결과 조회")
    def compensate(self, operation_id): raise NotImplementedError("C: 승인된 소유 객체 보상")
