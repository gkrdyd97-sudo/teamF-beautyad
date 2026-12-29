"""A 단계 승인용 로컬 API. C의 Workflow와 API를 그대로 쓰고 수집·분석만 실제 구현으로 넣는다.

실행: uv run --locked --env-file .env python -m app.collection.server
기획·영상·저장은 Mock이라 HITL 2 이후에도 비용이나 외부 쓰기가 없다. 기본 API(app.api)는 계속 Mock 전용이다.
"""
from __future__ import annotations

from app.api.app import create_app
from app.collection.service import BeautyCollection
from app.collection.worksheet import root_dir
from app.orchestration.workflow import Workflow

PORT = 8010  # 기본 Mock API(8000)와 동시에 켜도 섞이지 않게 한다


def main() -> None:
    import uvicorn

    folder = root_dir()
    folder.mkdir(parents=True, exist_ok=True)
    flow = Workflow(str(folder / "workflow.db"), str(folder / "checkpoints.db"), collection=BeautyCollection())
    try:
        uvicorn.run(create_app(flow), host="127.0.0.1", port=PORT)
    finally:
        flow.close()


if __name__ == "__main__":
    main()
