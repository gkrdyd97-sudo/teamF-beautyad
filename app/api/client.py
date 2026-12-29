"""Streamlit에서 재사용하는 작은 API client. 쓰기는 자동 재전송하지 않는다."""
import httpx


class BeautyClient:
    def __init__(self, base_url, trigger_token, approver_token, client=None):
        self.base=base_url.rstrip("/")
        self.trigger,self.approver=trigger_token,approver_token
        self.http=client or httpx.Client(timeout=60,follow_redirects=False)

    def call(self, method, path, payload=None, *, trigger=False):
        response=self.http.request(method,self.base+path,json=payload,
            headers={"Authorization":"Bearer "+(self.trigger if trigger else self.approver)})
        response.raise_for_status()
        return response.json()

    def close(self): self.http.close()
