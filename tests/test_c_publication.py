"""Google/Slack 공식 HTTP 경계 모의 시험. 실제 네트워크·계정·비용 없음."""
import hashlib
import json
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import unquote

import httpx
from app.integrations.errors import ConfirmedNoWrite, OutcomeUnknown
from app.integrations.service import ExternalPublication
from app.orchestration.workflow import Workflow
from app.shared.schemas import VideoResult
from tests.c_helpers import advance, request


class FakeCloud:
    def __init__(self):
        self.files={};self.rows=[];self.messages=[];self.calls=[];self.lose_upload=False;self.slack_denied=False
        self.compensations=[]
        self.session_meta=None

    def __call__(self,r):
        self.calls.append((r.method,r.url.host,r.url.path))
        path=unquote(r.url.path)
        if r.url.host=="www.googleapis.com":
            if r.method=="GET" and path.endswith("/files"):
                oid=re.search(r"value='([^']+)'",r.url.params["q"])[1]
                return httpx.Response(200,json={"files":[f for f in self.files.values() if f["appProperties"]["operation_id"]==oid]})
            if r.method=="POST":
                if r.url.params.get("uploadType")=="resumable":
                    self.session_meta=json.loads(r.content)
                    return httpx.Response(200,headers={"Location":"https://www.googleapis.com/upload/drive/v3/files?upload_id=fake"})
                meta=json.loads(r.content.split(b"\r\n\r\n",1)[1].split(b"\r\n--",1)[0])
                file={"id":"f"+str(len(self.files)+1),"parents":meta["parents"],"appProperties":meta["appProperties"],
                      "sha256Checksum":meta["appProperties"]["video_sha256"]}
                self.files[file["id"]]=file
                if self.lose_upload: raise httpx.ReadTimeout("response lost",request=r)
                return httpx.Response(200,json={"id":file["id"]})
            if r.method=="PUT":
                meta=self.session_meta
                self.files["resumable"]={"id":"resumable","parents":meta["parents"],"appProperties":meta["appProperties"],
                                          "sha256Checksum":hashlib.sha256(r.content).hexdigest()}
                return httpx.Response(200,json={"id":"resumable"})
            if r.method=="PATCH":
                self.compensations.append("drive");self.files.pop(path.rsplit("/",1)[1],None)
                return httpx.Response(200,json={"trashed":True})
        if r.url.host=="sheets.googleapis.com":
            if r.method=="GET": return httpx.Response(200,json={"values":self.rows})
            if path.endswith(":append"):
                self.rows.extend(json.loads(r.content)["values"])
                return httpx.Response(200,json={"updates":{"updatedRows":1}})
            if path.endswith(":clear"):
                self.compensations.append("sheets")
                index=int(re.search(r"!A(\d+):",path)[1])-1
                self.rows[index]=[]
                return httpx.Response(200,json={})
        if r.url.host=="slack.com":
            if path.endswith("conversations.history"): return httpx.Response(200,json={"ok":True,"messages":self.messages})
            if path.endswith("chat.postMessage"):
                if self.slack_denied: return httpx.Response(200,json={"ok":False,"error":"not_in_channel"})
                data=json.loads(r.content)
                self.messages.append({"ts":"1.2","metadata":data["metadata"]})
                return httpx.Response(200,json={"ok":True,"ts":"1.2"})
            if path.endswith("chat.delete"):
                self.compensations.append("slack");self.messages=[]
                return httpx.Response(200,json={"ok":True})
        raise AssertionError(f"예상하지 않은 외부 요청 {r.method} {r.url.host} {r.url.path}")


class PublicationTest(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"approved.mp4"
        self.data=bytes.fromhex("00000018667479706d703432")+b"silent-test-fixture"
        self.path.write_bytes(self.data)
        self.cloud=FakeCloud()
        self.http=httpx.Client(transport=httpx.MockTransport(self.cloud));self.addCleanup(self.http.close)
        self.service=ExternalPublication(drive_folder_id="test-folder",spreadsheet_id="test-sheet",slack_channel_id="test-channel",
            artifact_root=self.tmp.name,google_token="fake-google",slack_token="fake-slack",enable_writes=True,client=self.http)
        self.video=VideoResult(operation_id="job-c:video:1",video_version=1,provider_task_id="fake-provider",status="COMPLETED",
            artifact_ref=str(self.path),video_sha256=hashlib.sha256(self.data).hexdigest(),used_credits=2)

    def test_upload_readback_repeat_and_compensation(self):
        op="job-c:drive:1"
        first=self.service.upload_drive(op,self.video)
        self.assertEqual(self.service.upload_drive(op,self.video),first)
        self.assertEqual(sum(m=="POST" for m,_,_ in self.cloud.calls),1)
        self.assertTrue(self.service.compensate(op))
        self.assertIsNone(self.service.verify_drive(op))

    def test_upload_timeout_lookup_without_reupload(self):
        self.cloud.lose_upload=True
        with self.assertRaises(OutcomeUnknown): self.service.upload_drive("job-c:drive:1",self.video)
        self.assertIsNotNone(self.service.verify_drive("job-c:drive:1"))
        self.assertEqual(sum(m=="POST" for m,_,_ in self.cloud.calls),1)

    def test_changed_file_and_write_gate(self):
        self.path.write_bytes(self.data+b"changed")
        with self.assertRaises(ConfirmedNoWrite): self.service.upload_drive("job-c:drive:1",self.video)
        self.assertEqual(self.cloud.calls,[])
        self.path.write_bytes(self.data)
        self.service.enabled=False
        with self.assertRaises(ConfirmedNoWrite): self.service.upload_drive("job-c:drive:1",self.video)
        self.assertFalse(any(method!="GET" for method,_,_ in self.cloud.calls))

    def test_sheet_raw_readback_and_clear(self):
        op="job-c:sheets:1";data={"job_id":"job-c","product_id":"=dangerous-formula","drive_file_id":"file1"}
        expected=self.service.write_sheet(op,data)
        self.assertEqual(expected,self.service.write_sheet(op,data))
        self.assertEqual(len(self.cloud.rows),1)
        self.assertTrue(self.service.compensate(op))
        self.assertIsNone(self.service.verify_sheet(op))

    def test_slack_readback_and_repeat(self):
        op="job-c:slack:1";data={"job_id":"job-c","sheet_row_key":"job-c:sheets:1"}
        expected=self.service.notify_slack(op,data)
        self.assertEqual(expected,self.service.notify_slack(op,data))
        self.assertEqual(len(self.cloud.messages),1)

    def test_duplicate_external_objects_not_accepted(self):
        self.service.upload_drive("job-c:drive:1",self.video)
        self.cloud.files["duplicate"]=dict(next(iter(self.cloud.files.values())),id="duplicate")
        with self.assertRaises(OutcomeUnknown): self.service.verify_drive("job-c:drive:1")

    def test_graph_uses_http_adapters_only_after_h4_and_reverse_compensates(self):
        # 공급자와 HTTP 모두 가짜다. integration 표시는 실제 서비스 증빙이 아니다.
        from app.video.mock import MockVideo
        class LocalVideo(MockVideo):
            def get_video_status(inner,op,task,version):
                return self.video.model_copy(update={"operation_id":op,"provider_task_id":task,"video_version":version})
        w=Workflow(video=LocalVideo(),publication=self.service,mode="integration",poll_interval=1,usage_basis="provider_verified")
        self.addCleanup(w.close)
        with patch("app.orchestration.graph.time.sleep"):
            s=advance(w,w.start("http-fakes","oliveyoung","https://example.com"),3)
            self.assertEqual(s["status"],"WAITING_VIDEO_APPROVAL")
            self.assertEqual(self.cloud.calls,[])
            self.cloud.slack_denied=True
            s=advance(w,s)
        self.assertEqual(s["status"],"COMPENSATED")
        self.assertEqual(self.cloud.compensations,["sheets","drive"])
        self.assertEqual(self.cloud.files,{})

    def test_default_workflow_refuses_external_adapter(self):
        with self.assertRaises(ValueError): Workflow(publication=self.service)

    def test_large_video_uses_single_resumable_session(self):
        data=self.data+b"x"*(5*1024*1024)
        self.path.write_bytes(data)
        video=self.video.model_copy(update={"video_sha256":hashlib.sha256(data).hexdigest()})
        result=self.service.upload_drive("job-c:drive:1",video)
        self.assertEqual(result["file_id"],"resumable")
        self.assertEqual(sum(method=="PUT" for method,_,_ in self.cloud.calls),1)
