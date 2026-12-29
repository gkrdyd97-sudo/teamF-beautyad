"""테스트 계정용 외부 adapter. 기본 API에 연결하지 않으며 쓰기 opt-in 필수.
쓰기 재시도 없음. operation_id로 재조회하고 이 실행이 만든 객체만 역순 보상한다.
"""
import hashlib
import json
import os
import re
from pathlib import Path
from urllib.parse import quote
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5
import httpx
from .errors import ConfirmedNoWrite, OutcomeUnknown
from .google_auth import google_token_provider

MULTIPART_LIMIT=5*1024*1024
MAX_BYTES=300*1024*1024

class ExternalPublication:
    external=True
    def __init__(self, *, drive_folder_id, spreadsheet_id, slack_channel_id, artifact_root,
                 google_token, slack_token, enable_writes=False, client=None, sheet_tab="Results"):
        for value in (drive_folder_id,spreadsheet_id,slack_channel_id,sheet_tab):
            if not re.fullmatch(r"[A-Za-z0-9_-]+",value or ""): raise ValueError("테스트 목적지 ID 확인 필요")
        self.folder,self.sheet,self.channel,self.tab=drive_folder_id,spreadsheet_id,slack_channel_id,sheet_tab
        self.root=Path(artifact_root).resolve()
        self.google_token,self.slack_token=google_token,slack_token
        self.enabled=enable_writes
        self.owned_client=client is None
        self.client=client or httpx.Client(timeout=httpx.Timeout(30,connect=5),follow_redirects=False)

    @classmethod
    def from_env(cls,**kwargs):
        return cls(drive_folder_id=os.environ.get("GOOGLE_DRIVE_FOLDER_ID",""),
            spreadsheet_id=os.environ.get("GOOGLE_SHEETS_ID",""),slack_channel_id=os.environ.get("SLACK_TEST_CHANNEL_ID",""),
            artifact_root=os.environ.get("VIDEO_ARTIFACT_ROOT","artifacts/video"),
            # 갱신 토큰 3개가 있으면 1시간짜리 접근 토큰을 자동으로 새로 받고, 없으면 GOOGLE_ACCESS_TOKEN을 쓴다.
            google_token=google_token_provider(),slack_token=lambda:os.environ.get("SLACK_BOT_TOKEN",""),
            enable_writes=os.environ.get("ENABLE_EXTERNAL_WRITES")=="approved-test-only",**kwargs)

    def close(self):
        if self.owned_client: self.client.close()

    def storage_plan(self):
        return {"drive":self.folder,"sheets":self.sheet,"slack":self.channel,"sheet_tab":self.tab}

    def _request(self,method,url,*,slack=False,**kwargs):
        token=self.slack_token if slack else self.google_token
        token=token() if callable(token) else token
        if not token: raise OutcomeUnknown("테스트 서비스 인증 필요")
        if method!="GET" and not self.enabled: raise ConfirmedNoWrite("외부 테스트 쓰기 미승인")
        headers={"Authorization":f"Bearer {token}",**kwargs.pop("headers",{})}
        for attempt in range(2 if method=="GET" else 1):
            try:
                response=self.client.request(method,url,headers=headers,**kwargs)
                if method=="GET" and response.status_code in (429,500,502,503,504) and attempt==0: continue
                response.raise_for_status()
                return response
            except httpx.HTTPStatusError as exc:
                if method!="GET" and exc.response.status_code in (400,401,403,404,409,422,429):
                    raise ConfirmedNoWrite("외부 서비스 쓰기 거부") from None
                raise OutcomeUnknown("외부 결과 재조회 필요") from None
            except httpx.TransportError:
                if method=="GET" and attempt==0: continue
                raise OutcomeUnknown("외부 응답 유실: 재제출 금지") from None

    def _slack(self,method,*,write=False,**payload):
        data=self._request("POST" if write else "GET",f"https://slack.com/api/{method}",slack=True,
            **({"json":payload} if write else {"params":payload})).json()
        if data.get("ok") is not True:
            if write and data.get("error") in ("invalid_auth","channel_not_found","not_in_channel","missing_scope"):
                raise ConfirmedNoWrite("Slack 쓰기 거부")
            raise OutcomeUnknown("Slack 결과 확인 불가")
        return data

    def _file(self,video):
        raw=video.artifact_ref or ""
        if raw.startswith(("http:","https:","mock:")): raise ConfirmedNoWrite("승인된 로컬 MP4 필요")
        path=Path(raw).resolve()
        if not path.is_relative_to(self.root) or not path.is_file() or path.stat().st_size>MAX_BYTES:
            raise ConfirmedNoWrite("허용된 디렉터리의 300 MiB 이하 MP4 필요")
        data=path.read_bytes()
        if data[4:8]!=b"ftyp" or hashlib.sha256(data).hexdigest()!=video.video_sha256:
            raise ConfirmedNoWrite("승인 영상 hash 불일치")
        return data

    def _drive_files(self,oid):
        if not re.fullmatch(r"[A-Za-z0-9:_-]+",oid): raise ValueError("operation ID 형식 오류")
        query=f"'{self.folder}' in parents and trashed = false and appProperties has {{ key='operation_id' and value='{oid}' }}"
        data=self._request("GET","https://www.googleapis.com/drive/v3/files",params={"q":query,
            "fields":"files(id,parents,appProperties,webViewLink,sha256Checksum),nextPageToken","pageSize":2}).json()
        files=data.get("files",[])
        if len(files)>1 or data.get("nextPageToken"): raise OutcomeUnknown("Drive operation 중복")
        return files

    def upload_drive(self,operation_id,video):
        data=self._file(video)
        existing=self.verify_drive(operation_id)
        if existing:
            if existing["video_sha256"]!=video.video_sha256: raise OutcomeUnknown("다른 승인 영상 존재")
            return existing
        boundary=uuid5(NAMESPACE_URL,operation_id).hex
        meta={"name":operation_id.replace(":","_")+".mp4","parents":[self.folder],
              "appProperties":{"operation_id":operation_id,"video_sha256":video.video_sha256}}
        if len(data)<=MULTIPART_LIMIT:
            content=(f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode()+json.dumps(meta).encode()
                +f"\r\n--{boundary}\r\nContent-Type: video/mp4\r\n\r\n".encode()+data+f"\r\n--{boundary}--\r\n".encode())
            self._request("POST","https://www.googleapis.com/upload/drive/v3/files",params={"uploadType":"multipart","fields":"id"},
                headers={"Content-Type":f"multipart/related; boundary={boundary}"},content=content)
        else:
            session=self._request("POST","https://www.googleapis.com/upload/drive/v3/files",
                params={"uploadType":"resumable","fields":"id"},json=meta,
                headers={"X-Upload-Content-Type":"video/mp4","X-Upload-Content-Length":str(len(data))})
            location=session.headers.get("Location","")
            parsed=urlsplit(location)
            if parsed.scheme!="https" or parsed.netloc!="www.googleapis.com" or parsed.path!="/upload/drive/v3/files":
                raise OutcomeUnknown("Drive upload session 주소 확인 불가")
            self._request("PUT",location,content=data,headers={"Content-Type":"video/mp4"})
        result=self.verify_drive(operation_id)
        if not result or result["video_sha256"]!=video.video_sha256: raise OutcomeUnknown("Drive 재조회 불일치")
        return result

    def verify_drive(self,operation_id):
        files=self._drive_files(operation_id)
        if not files: return None
        file=files[0]
        expected=file.get("appProperties",{}).get("video_sha256")
        actual=file.get("sha256Checksum")
        if not actual:
            content=self._request("GET",f"https://www.googleapis.com/drive/v3/files/{quote(file['id'],safe='')}",params={"alt":"media"}).content
            if len(content)>MAX_BYTES: raise OutcomeUnknown("Drive 검증 파일 크기 초과")
            actual=hashlib.sha256(content).hexdigest()
        if not expected or actual!=expected: raise OutcomeUnknown("Drive 원본 hash 불일치")
        return {"file_id":file["id"],"url":file.get("webViewLink") or f"https://drive.google.com/file/d/{file['id']}/view",
                "video_sha256":actual}

    def _sheet_match(self,oid):
        data=self._request("GET",f"https://sheets.googleapis.com/v4/spreadsheets/{self.sheet}/values/{quote(self.tab+'!A1:D1000',safe='')}").json().get("values",[])
        if len(data)>=1000: raise OutcomeUnknown("시트 조회 한도 도달")
        rows=[(i+1,r) for i,r in enumerate(data) if r and r[0]==oid]
        if len(rows)>1: raise OutcomeUnknown("동일 operation 시트 중복")
        return rows[0] if rows else None

    def write_sheet(self,operation_id,data):
        expected={"row_key":operation_id,**data}
        old=self.verify_sheet(operation_id)
        if old:
            if old!=expected: raise OutcomeUnknown("시트 기존 내용 불일치")
            return old
        row=[operation_id,data["job_id"],data["product_id"],data["drive_file_id"]]
        self._request("POST",f"https://sheets.googleapis.com/v4/spreadsheets/{self.sheet}/values/{quote(self.tab+'!A:D',safe='')}:append",
            params={"valueInputOption":"RAW","insertDataOption":"INSERT_ROWS"},json={"values":[row]})
        if self.verify_sheet(operation_id)!=expected: raise OutcomeUnknown("시트 기록 재조회 불일치")
        return expected

    def verify_sheet(self,operation_id):
        match=self._sheet_match(operation_id)
        if not match: return None
        if len(match[1])!=4: raise OutcomeUnknown("시트 컬럼 불일치")
        return dict(zip(("row_key","job_id","product_id","drive_file_id"),match[1]))

    def verify_slack(self,operation_id):
        cursor=None
        found=[]
        for _ in range(5):
            args={"channel":self.channel,"limit":100,"include_all_metadata":True}
            if cursor: args["cursor"]=cursor
            data=self._slack("conversations.history",**args)
            for msg in data.get("messages",[]):
                meta=msg.get("metadata",{})
                payload=meta.get("event_payload",{})
                if meta.get("event_type")=="teamf_completed" and payload.get("operation_id")==operation_id:
                    found.append({"message_id":msg["ts"],"job_id":payload["job_id"],"sheet_row_key":payload["sheet_row_key"]})
            cursor=data.get("response_metadata",{}).get("next_cursor")
            if not cursor: break
        if cursor or len(found)>1: raise OutcomeUnknown("Slack 전체 결과 확인 불가")
        return found[0] if found else None

    def notify_slack(self,operation_id,data):
        old=self.verify_slack(operation_id)
        if old:
            if any(old.get(k)!=v for k,v in data.items()): raise OutcomeUnknown("Slack 기존 결과 불일치")
            return old
        self._slack("chat.postMessage",write=True,channel=self.channel,client_msg_id=str(uuid5(NAMESPACE_URL,operation_id)),
            text=f"광고 제작 완료 · {data['job_id']} · {data['sheet_row_key']}",
            metadata={"event_type":"teamf_completed","event_payload":{"operation_id":operation_id,**data}})
        result=self.verify_slack(operation_id)
        if not result or any(result.get(k)!=v for k,v in data.items()): raise OutcomeUnknown("Slack 재조회 불일치")
        return result

    def compensate(self,operation_id):
        if ":drive:" in operation_id:
            files=self._drive_files(operation_id)
            if not files: return True
            self.verify_drive(operation_id)
            self._request("PATCH",f"https://www.googleapis.com/drive/v3/files/{quote(files[0]['id'],safe='')}",json={"trashed":True})
            return self.verify_drive(operation_id) is None
        if ":sheets:" in operation_id:
            match=self._sheet_match(operation_id)
            if not match: return True
            row=match[0]
            self._request("POST",f"https://sheets.googleapis.com/v4/spreadsheets/{self.sheet}/values/{quote(f'{self.tab}!A{row}:D{row}',safe='')}:clear",json={})
            return self.verify_sheet(operation_id) is None
        if ":slack:" in operation_id:
            old=self.verify_slack(operation_id)
            if not old: return True
            self._slack("chat.delete",write=True,channel=self.channel,ts=old["message_id"])
            return self.verify_slack(operation_id) is None
        raise ValueError("보상 대상 operation 종류 불명")
