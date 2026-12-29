"""전체 화면 테스트. 메모리 DB와 임시 폴더, 가상 상품만 쓰며 외부 호출은 없다."""
import hashlib
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from app.collection.clipboard import import_ranking
from app.collection.service import BeautyCollection
from app.orchestration.workflow import Workflow
from app.shared.schemas import VideoResult
from app.video.mock import MockVideo
from tests.test_collection_service import PID, card, copied, full_sheet

APP = str(Path(__file__).resolve().parents[1] / "ui/teamf_app.py")
HOME, COLLECT, REVIEW, LOGS = "작업 현황", "상품 수집·분석", "승인·제작", "실행 로그·오류"


class FileVideo(MockVideo):
    """미리보기 확인용 가상 MP4. 실제 영상은 아니다."""
    def __init__(self, folder):
        self.path = Path(folder) / "v.mp4"
        self.path.write_bytes(b"\0\0\0\x18ftypmp42fake")

    def get_video_status(self, operation_id, provider_task_id, video_version):
        return VideoResult(operation_id=operation_id, video_version=video_version, provider_task_id=provider_task_id,
                           status="COMPLETED", used_credits=2, artifact_ref=str(self.path),
                           video_sha256=hashlib.sha256(self.path.read_bytes()).hexdigest())


@unittest.skipUnless(importlib.util.find_spec("streamlit"), "ui 선택 의존성 미설치")
class TeamFUiTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, {
            "TEAMF_COLLECTION_DIR": tmp.name, "TEAMF_COMPARISON_DIR": tmp.name + "/cmp",
            "VIDEO_ARTIFACT_ROOT": tmp.name, "LOCAL_TRIGGER_TOKEN": "t", "LOCAL_APPROVER_TOKEN": "a",
            "LOCAL_APPROVER_ID": "reviewer", "API_BASE_URL": "", "TEAMF_COLLECTION_API_URL": ""})
        env.start()
        self.addCleanup(env.stop)

    def serve(self, **services):
        """C의 실제 API. 화면의 HTTP 요청만 TestClient로 돌린다."""
        from fastapi.testclient import TestClient
        from app.api.app import create_app
        from app.api.client import BeautyClient
        flow = Workflow(**services)
        self.addCleanup(flow.close)
        http = TestClient(create_app(flow))

        def transport(request):
            got = http.request(request.method, str(request.url), headers=dict(request.headers), content=request.content)
            return httpx.Response(got.status_code, content=got.content, headers=dict(got.headers), request=request)
        client = patch("app.api.client.BeautyClient", side_effect=lambda *a: BeautyClient(
            *a, httpx.Client(transport=httpx.MockTransport(transport))))
        client.start()
        self.addCleanup(client.stop)
        return flow

    def open(self, page=REVIEW, server="전체 Mock"):
        from streamlit.testing.v1 import AppTest
        at = AppTest.from_file(APP, default_timeout=30)
        at.session_state["page"], at.session_state["server"] = page, server
        return self.ok(at.run())

    def ok(self, at):
        self.assertFalse([e.value for e in at.exception])
        return at

    def button(self, at, label):
        return next(b for b in at.button if b.label == label)

    def click(self, at, label):
        self.assertFalse(self.button(at, label).disabled, label)
        return self.ok(self.button(at, label).click().run())

    def start(self, at, fault="none"):
        next(s for s in at.selectbox if s.label == "장애 시험").set_value(fault)
        self.click(at, "Mock 작업 시작")

    def assets(self, at, feature="F001", image="IMG001"):
        next(m for m in at.multiselect if m.label == "광고에 쓸 특징").set_value([feature])
        next(m for m in at.multiselect if m.label.startswith("광고에 쓸 이미지")).set_value([image]).run()
        self.click(at, "특징·이미지 승인")

    def to_script(self, at, fault="none"):
        self.start(at, fault)
        self.click(at, "상품 승인")
        self.assets(at)

    def confirm(self, at, label):
        self.assertTrue(self.button(at, label).disabled)  # 확인 표시 전에는 승인할 수 없다
        next(c for c in at.checkbox if "확인했습니다" in c.label).check().run()
        self.click(at, label)

    def test_mock_job_through_four_approvals(self):
        flow = self.serve()
        at = self.open()
        self.to_script(at)
        self.assertEqual(flow.list_jobs()[0]["status"], "WAITING_SCRIPT_APPROVAL")
        self.assertEqual(flow.store.operations(flow.list_jobs()[0]["job_id"]), [])  # HITL 3 전에는 영상 요청 없음
        self.confirm(at, "대본 승인·영상 제작")
        snap = flow.list_jobs()[0]
        self.assertEqual(snap["status"], "WAITING_VIDEO_APPROVAL")
        self.assertEqual([o["kind"] for o in flow.store.operations(snap["job_id"])], ["video"])
        self.confirm(at, "영상 승인·저장")
        self.assertEqual(flow.list_jobs()[0]["status"], "SUCCEEDED")
        self.assertTrue(any("Mock 결과입니다" in i.value for i in at.info))
        self.ok(at.radio(key="page").set_value(HOME).run())
        self.assertEqual({m.label: m.value for m in at.metric}["완료"], "1")
        self.ok(at.radio(key="page").set_value(LOGS).run())
        self.assertFalse(at.error)
        self.assertEqual(len(at.dataframe[0].value), 4)  # video, drive, sheets, slack

    def test_revision_needs_new_approval_and_stops_at_video_limit(self):
        flow = self.serve()
        at = self.open()
        self.to_script(at)
        self.confirm(at, "대본 승인·영상 제작")
        next(t for t in at.text_area if t.label == "수정 요청").set_value("더 밝게").run()
        self.click(at, "수정 요청 보내기")
        snap = flow.list_jobs()[0]
        self.assertEqual((snap["status"], snap["payload"]["script_version"]), ("WAITING_SCRIPT_APPROVAL", 2))
        self.assertTrue(any("더 밝게" in i.value for i in at.info))
        self.confirm(at, "대본 승인·영상 제작")
        self.assertTrue(next(t for t in at.text_area if t.label == "수정 요청").disabled)
        self.click(at, "작업 취소")
        self.assertEqual(flow.list_jobs()[0]["status"], "REJECTED")
        self.ok(at.radio(key="page").set_value(HOME).run())
        self.assertEqual(at.dataframe[0].value["사용 크레딧"].tolist(), [4])  # 취소해도 두 번의 비용은 남는다

    def test_home_opens_waiting_job(self):
        flow = self.serve()
        first = flow.start("one", "oliveyoung", "https://example.com/mock-ranking")
        flow.start("two", "coupang", "https://example.com/mock-ranking")
        at = self.open(HOME)
        self.ok(at.button(key="open:" + first["job_id"]).click().run())
        self.assertEqual(at.radio(key="page").value, REVIEW)
        self.assertEqual(at.selectbox(key="job").value, first["job_id"])

    def test_stopped_job_explains_and_does_not_offer_retry(self):
        self.serve()
        at = self.open()
        self.to_script(at, "video_timeout")
        self.confirm(at, "대본 승인·영상 제작")
        self.assertTrue(any("다시 만들지 마세요" in e.value for e in at.error))
        self.click(at, "로그 보기")
        self.assertEqual(at.radio(key="page").value, LOGS)
        self.assertFalse(any(b.label == "안전 대조" for b in at.button))

    def test_failed_analysis_can_be_reselected(self):
        flow = self.serve()
        at = self.open()
        self.start(at)
        with patch("app.collection.mock.MockCollection.analyze_product", side_effect=ValueError("bad")):
            self.click(at, "상품 승인")
        self.assertTrue(any("분석에 실패해" in e.value for e in at.error))
        self.assertFalse(any(b.label == "특징·이미지 승인" for b in at.button))
        self.click(at, "상품 다시 고르기")
        self.assertEqual(flow.list_jobs()[0]["status"], "WAITING_SELECTION")

    def test_real_collection_and_video_preview(self):
        import_ranking(self.root, copied(card(PID, 1, "가상 수분 크림")), None)
        (self.root / PID).mkdir()
        (self.root / PID / "product.json").write_text(json.dumps(full_sheet(), ensure_ascii=False), encoding="utf-8")
        flow = self.serve(collection=BeautyCollection(root=self.root), video=FileVideo(self.root))
        at = self.open(COLLECT, "실제 수집·분석")
        self.assertEqual(at.selectbox(key="pid").value, PID)
        self.ok(at.radio(key="page").set_value(REVIEW).run())
        self.click(at, "작업 시작")
        self.click(at, "상품 승인")
        self.assets(at, "EFF1", "IMG002")
        self.confirm(at, "대본 승인·영상 제작")
        self.assertEqual(flow.list_jobs()[0]["status"], "WAITING_VIDEO_APPROVAL")
        self.assertFalse(at.error)
        self.assertTrue(at.get("video"))
        (self.root / "v.mp4").write_bytes(b"\0\0\0\x18ftypmp42changed")  # 승인 대상과 달라진 파일은 보여 주지 않는다
        self.ok(at.run())
        self.assertFalse(at.get("video"))
        self.assertTrue(any("불러오지 못해" in e.value for e in at.error))
        next(c for c in at.checkbox if "확인했습니다" in c.label).check().run()
        self.assertTrue(self.button(at, "영상 승인·저장").disabled)

    def test_server_down_and_missing_token(self):
        from app.api.client import BeautyClient

        def refuse(request):
            raise httpx.ConnectError("refused", request=request)
        with patch("app.api.client.BeautyClient", side_effect=lambda *a: BeautyClient(
                *a, httpx.Client(transport=httpx.MockTransport(refuse)))):
            at = self.open(HOME)
            self.assertTrue(any("꺼져 있습니다" in i.value for i in at.info))
            self.assertIn("app.api", at.code[0].value)
        with patch.dict(os.environ, {"LOCAL_APPROVER_TOKEN": ""}):
            self.assertTrue(any("토큰이 필요합니다" in i.value for i in self.open(HOME).info))


if __name__ == "__main__":
    unittest.main()
