"""Streamlit 실제 폼을 조작하고 TestClient API로 네 단계 승인을 진행한다."""
import importlib.util
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
import httpx


@unittest.skipUnless(importlib.util.find_spec("streamlit"),"ui 선택 의존성 미설치")
class StreamlitTest(unittest.TestCase):
    def test_mock_creation_and_four_approval_forms(self):
        from streamlit.testing.v1 import AppTest
        from fastapi.testclient import TestClient
        from app.api.app import create_app
        from app.api.client import BeautyClient
        from app.orchestration.workflow import Workflow
        with patch.dict(os.environ,{"LOCAL_TRIGGER_TOKEN":"ui-trigger","LOCAL_APPROVER_TOKEN":"ui-approve","LOCAL_APPROVER_ID":"ui-reviewer"}):
            w=Workflow()
            try:
                with TestClient(create_app(w)) as server:
                    def transport(request):
                        result=server.request(request.method,str(request.url),headers=dict(request.headers),content=request.content)
                        return httpx.Response(result.status_code,content=result.content,headers=dict(result.headers))
                    def client(base,trigger,approver):
                        return BeautyClient(base,trigger,approver,httpx.Client(transport=httpx.MockTransport(transport)))
                    with patch("app.api.client.BeautyClient",side_effect=client):
                        at=AppTest.from_file(str(Path(__file__).resolve().parents[1]/"ui/orchestration_app.py"),default_timeout=20).run()
                        self.assertFalse(list(at.exception))
                        next(b for b in at.button if b.label=="Mock 작업 생성").click().run()
                        self.assertFalse(list(at.exception))
                        next(b for b in at.button if b.label=="검토 결과 제출").click().run()
                        next(m for m in at.multiselect if m.label=="광고에 사용할 특징").set_value(["F001"])
                        next(m for m in at.multiselect if m.label.startswith("사용할 이미지")).set_value(["IMG001"])
                        next(b for b in at.button if b.label=="검토 결과 제출").click().run()
                        self.assertFalse(list(at.exception))
                        next(b for b in at.button if b.label=="검토 결과 제출").click().run()
                        next(b for b in at.button if b.label=="검토 결과 제출").click().run()
                        self.assertFalse(list(at.exception))
                        snapshots=w.list_jobs()
                        self.assertEqual(snapshots[0]["status"],"SUCCEEDED")
                        self.assertTrue(any("최종 결과" in h.value for h in at.subheader))
            finally: w.close()
