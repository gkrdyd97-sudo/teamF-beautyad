import os
import unittest
from unittest.mock import Mock, patch

from app.collection.mock import MockCollection
from app.integrations.mock import MockPublication
from scripts.run_live import APPROVAL, build_workflow, check_environment
from tests.test_video_service import IMG

FULL = {"ENABLE_EXTERNAL_WRITES": APPROVAL, "LOCAL_TRIGGER_TOKEN": "t", "LOCAL_APPROVER_TOKEN": "a",
        "OPENAI_API_KEY": "k", "GOOGLE_ACCESS_TOKEN": "g", "GOOGLE_DRIVE_FOLDER_ID": "d", "GOOGLE_SHEETS_ID": "s",
        "SLACK_BOT_TOKEN": "b", "SLACK_TEST_CHANNEL_ID": "c"}


class LiveEntryTest(unittest.TestCase):
    def test_refuses_without_approval_or_with_missing_values(self):
        with self.assertRaisesRegex(SystemExit, "approved-test-only"):
            check_environment({**FULL, "ENABLE_EXTERNAL_WRITES": ""})
        with self.assertRaisesRegex(SystemExit, "SLACK_BOT_TOKEN"):
            check_environment({**FULL, "SLACK_BOT_TOKEN": ""})
        check_environment(FULL)

    @patch.dict(os.environ, {"TEAMF_MODEL_URL": IMG})
    def test_builds_integration_teamf_flow_without_network(self):
        video = Mock(spec=["submit_video", "get_video_status"])
        flow = build_workflow(collection=MockCollection(), creative=Mock(spec=["generate_script"]), video=video,
                              publication=MockPublication.__new__(MockPublication), db_path=":memory:",
                              checkpoint_path=":memory:")
        self.addCleanup(flow.close)
        self.assertEqual(flow.mode, "integration")
        state = flow.start("live-test", "oliveyoung", "https://example.com/rank")
        self.assertEqual(state["status"], "WAITING_SELECTION")
        video.submit_video.assert_not_called()

    def test_preflight_rejects_wrong_service(self):
        with self.assertRaisesRegex(TypeError, "서비스 함수 누락"):
            build_workflow(collection=object(), creative=object(), video=object(), publication=object(),
                           db_path=":memory:", checkpoint_path=":memory:")
