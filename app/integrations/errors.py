class ConfirmedNoWrite(RuntimeError):
    """서비스가 해당 쓰기를 수행하지 않았음을 확인한 실패."""


class OutcomeUnknown(RuntimeError):
    """조회/쓰기 결과를 확인할 수 없음. 쓰기 자동 재전송 금지."""
