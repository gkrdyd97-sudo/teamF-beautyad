"""Google 접근 토큰 공급자. 갱신 토큰(refresh token)으로 1시간짜리 접근 토큰을 필요할 때 새로 받는다.

GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET / GOOGLE_REFRESH_TOKEN이 모두 있으면 이 방식, 없으면 기존
GOOGLE_ACCESS_TOKEN을 그대로 쓴다. 토큰 값은 출력·기록하지 않는다. 갱신 실패는 빈 값으로 돌려주어
ExternalPublication이 쓰기 전에 '인증 필요'로 멈추게 한다(쓰기 재전송 없음).

  python -m app.integrations.google_auth --check   갱신 + 테스트 폴더 읽기만 확인(쓰기 없음)
"""
from __future__ import annotations

import os
import time
from threading import Lock

import httpx

TOKEN_URL = "https://oauth2.googleapis.com/token"
REFRESH_VARS = ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN")


def refresh_configured(env=os.environ) -> bool:
    return all(env.get(name, "").strip() for name in REFRESH_VARS)


class RefreshingToken:
    def __init__(self, client_id: str, client_secret: str, refresh_token: str, *,
                 client: httpx.Client | None = None, clock=time.time, margin: float = 120):
        self._form = {"client_id": client_id, "client_secret": client_secret,
                      "refresh_token": refresh_token, "grant_type": "refresh_token"}
        self._client = client or httpx.Client(timeout=httpx.Timeout(20, connect=5), follow_redirects=False)
        self._clock, self._margin = clock, margin
        self._token, self._expires = "", 0.0
        self._lock = Lock()
        self.last_error = ""

    @classmethod
    def from_env(cls, env=os.environ, **kwargs) -> "RefreshingToken":
        return cls(*(env[name].strip() for name in REFRESH_VARS), **kwargs)

    def __call__(self) -> str:
        with self._lock:
            if self._token and self._clock() < self._expires - self._margin:
                return self._token
            try:
                response = self._client.post(TOKEN_URL, data=self._form)
                data = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
                if response.status_code != 200 or not isinstance(data.get("access_token"), str):
                    # invalid_grant: 갱신 토큰 만료·취소(테스트 앱은 7일). 값은 남기지 않고 오류 이름만 남긴다.
                    self.last_error = str(data.get("error") or f"HTTP {response.status_code}")
                    self._token, self._expires = "", 0.0
                    return ""
            except (httpx.HTTPError, ValueError) as exc:
                self.last_error = type(exc).__name__
                return ""
            self._token = data["access_token"]
            self._expires = self._clock() + float(data.get("expires_in") or 3600)
            self.last_error = ""
            return self._token


def google_token_provider(env=os.environ):
    if refresh_configured(env):
        return RefreshingToken.from_env(env)
    return lambda: env.get("GOOGLE_ACCESS_TOKEN", "")


def main() -> int:
    import argparse
    import json
    parser = argparse.ArgumentParser(description="Google 토큰 확인(쓰기 없음)")
    parser.add_argument("--check", action="store_true")
    parser.parse_args()
    mode = "refresh_token" if refresh_configured() else "access_token"
    provider = google_token_provider()
    token = provider()
    report = {"mode": mode, "token": bool(token)}
    if not token:
        report["error"] = getattr(provider, "last_error", "") or "GOOGLE_ACCESS_TOKEN 없음"
    folder = os.environ.get("GOOGLE_DRIVE_FOLDER_ID", "")
    if token and folder:
        r = httpx.get(f"https://www.googleapis.com/drive/v3/files/{folder}",
                      params={"fields": "id,name,capabilities/canAddChildren", "supportsAllDrives": "true"},
                      headers={"Authorization": f"Bearer {token}"}, timeout=20)
        report["drive_folder"] = r.status_code == 200 and r.json().get("capabilities", {}).get("canAddChildren") is True
        report["drive_status"] = r.status_code
    print(json.dumps(report, ensure_ascii=False))
    return 0 if token and report.get("drive_folder") else 1


if __name__ == "__main__":
    raise SystemExit(main())
