"""실제 연동 API 실행 (초안, C 검토 필요).

A 수집(BeautyCollection), B 대본·영상(TeamFWorkflow 기본값), C 저장·알림(ExternalPublication)을
integration 모드로 묶어 기존 API(create_app)에 넣는다. 기본 API(`python -m app.api`)는 그대로 Mock이다.

- Docker가 아니라 이 PC에서 실행한다. Higgsfield 로그인이 PC 키링에 있기 때문이다.
- 실제 계정·비용·외부 쓰기가 생기므로 ENABLE_EXTERNAL_WRITES=approved-test-only일 때만 켠다(assemble()과 같은 승인 값).
- 테스트 워크스페이스의 Drive·Sheets·Slack 값만 쓴다. 키·토큰은 출력하지 않는다.

    uv run --locked --env-file .env --group video --with keyring python -m scripts.run_live

n8n(Docker)에서는 URL을 http://host.docker.internal:8000/jobs 로, Body의 source_url을 올리브영 랭킹 주소로 보낸다.
"""
from __future__ import annotations

import os

APPROVAL = "approved-test-only"


def check_environment(env=os.environ) -> None:
    """실행 전 확인. 값은 보지 않고 있는지만 본다. 빠진 항목 이름을 모아 한 번에 알린다."""
    if env.get("ENABLE_EXTERNAL_WRITES") != APPROVAL:
        raise SystemExit(f"실제 연동은 ENABLE_EXTERNAL_WRITES={APPROVAL} 승인 후에만 실행합니다.")
    needed = ["LOCAL_TRIGGER_TOKEN", "LOCAL_APPROVER_TOKEN", "OPENAI_API_KEY", "GOOGLE_ACCESS_TOKEN",
              "GOOGLE_DRIVE_FOLDER_ID", "GOOGLE_SHEETS_ID", "SLACK_BOT_TOKEN", "SLACK_TEST_CHANNEL_ID"]
    missing = [name for name in needed if not env.get(name)]
    if missing:
        raise SystemExit("환경변수 없음: " + ", ".join(missing))


def build_workflow(*, collection=None, creative=None, video=None, publication=None,
                   db_path=None, checkpoint_path=None, usage_basis="provider_verified", poll_interval=20):
    """테스트에서 서비스를 바꿔 끼울 수 있게 조립만 따로 둔다. 네트워크 호출은 하지 않는다."""
    from app.collection.service import BeautyCollection
    from app.creative.service import BeautyCreative
    from app.integrations.service import ExternalPublication
    from app.orchestration.integration import contract_preflight
    from app.video.teamf import TeamFWorkflow, team_video

    collection = collection or BeautyCollection()
    creative = creative or BeautyCreative()
    video = video or team_video()
    publication = publication or ExternalPublication.from_env()
    # C의 assemble()과 같은 검사: 서비스를 실행하지 않고 공통 인터페이스 인자만 맞춰 본다.
    contract_preflight(collection, creative, video, publication)
    return TeamFWorkflow(db_path or os.environ.get("LIVE_WORKFLOW_DB_PATH", "live-workflow.db"),
                         checkpoint_path or os.environ.get("LIVE_CHECKPOINT_DB_PATH", "live-checkpoints.db"),
                         collection=collection, creative=creative, video=video, publication=publication,
                         mode="integration",
                         # B 영상은 Higgsfield 거래 내역으로 실제 사용 크레딧을 잰다(measure_credits). C 확인 필요.
                         usage_basis=usage_basis, poll_interval=poll_interval)


def main() -> None:
    import uvicorn
    from app.api.app import create_app

    check_environment()
    flow = build_workflow()
    try:
        uvicorn.run(create_app(workflow=flow), host="127.0.0.1", port=int(os.environ.get("LIVE_API_PORT", "8000")))
    finally:
        flow.close()


if __name__ == "__main__":
    main()
