"""Higgsfield public OAuth client. Never print codes or tokens."""
import argparse
import base64
import hashlib
import json
import secrets
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from app.video.service import HiggsfieldMcp, MCP_URL, McpError

ISSUER = "https://higgsfield.ai/_clerk"
REDIRECT = "http://127.0.0.1:48931/callback"
SERVICE = "TeamF-Beauty-Higgsfield"
SCOPE = "openid email offline_access"


def load():
    import keyring
    return json.loads(keyring.get_password(SERVICE, "oauth") or "{}")


def save(record):
    import keyring
    keyring.set_password(SERVICE, "oauth", json.dumps(record))


def register():
    if load().get("client_id"):
        return
    res = httpx.post(ISSUER + "/oauth/register", timeout=20, json={
        "client_name": "Team F Beauty Video", "redirect_uris": [REDIRECT],
        "token_endpoint_auth_method": "none", "response_types": ["code"],
        "grant_types": ["authorization_code", "refresh_token"], "scope": SCOPE})
    res.raise_for_status()
    save({"client_id": res.json()["client_id"]})


def exchange(record, **grant):
    res = httpx.post(ISSUER + "/oauth/token", timeout=20, data={
        "client_id": record["client_id"], "resource": MCP_URL, **grant})
    res.raise_for_status()
    data = res.json()
    token = data["access_token"]
    save({"client_id": record["client_id"], "access_token": token,
          "expires": time.time() + int(data.get("expires_in", 0)),
          "refresh_token": data.get("refresh_token") or grant.get("refresh_token")})
    return token


def access_token():
    record = load()
    if record.get("expires", 0) > time.time() + 60:
        return record["access_token"]
    if record.get("refresh_token"):
        return exchange(record, grant_type="refresh_token", refresh_token=record["refresh_token"])
    raise RuntimeError("OAuth login required")


def login():
    register()
    record = load()
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state = secrets.token_urlsafe(32)
    reply = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            if (url.path != "/callback" or query.get("state") != [state]
                    or query.get("iss", [ISSUER]) != [ISSUER]):
                self.send_error(400)
                return
            reply["code"] = query.get("code", [""])[0]
            self.send_response(200)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b"Team F received the login response. You can close this tab.")

    with HTTPServer(("127.0.0.1", 48931), Callback) as server:
        server.timeout = 1
        url = ISSUER + "/oauth/authorize?" + urlencode({
            "client_id": record["client_id"], "redirect_uri": REDIRECT,
            "response_type": "code", "scope": SCOPE, "state": state, "resource": MCP_URL,
            "code_challenge": challenge, "code_challenge_method": "S256"})
        if not webbrowser.open(url):
            raise RuntimeError("Browser unavailable")
        deadline = time.monotonic() + 300
        while not reply and time.monotonic() < deadline:
            server.handle_request()
    if not reply.get("code"):
        raise RuntimeError("Login cancelled or expired")
    exchange(record, grant_type="authorization_code", redirect_uri=REDIRECT,
             code=reply["code"], code_verifier=verifier)


def check():
    with httpx.Client(timeout=20) as client:
        mcp = HiggsfieldMcp(client, token=access_token())
        mcp._ensure_session()
        params = {}
        found = {}
        for _ in range(20):
            page = mcp._rpc("tools/list", params)
            for tool in page["tools"]:
                found[tool["name"]] = tool.get("inputSchema", {})
            if not page.get("nextCursor"):
                break
            params = {"cursor": page["nextCursor"]}
        for name in sorted(found):
            if "video" in name or "job" in name:
                print(name, list(found[name].get("properties", {})))
        for name, field in [("generate_video", "params"), ("job_status", "jobId")]:
            if field not in found.get(name, {}).get("properties", {}):
                raise RuntimeError("MCP input mismatch: " + name)
        print("MCP tool names and top-level input fields verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["register", "login", "check"])
    action = parser.parse_args().action
    try:
        if action == "register":
            register()
            print("OAuth client ready")
        else:
            if action == "login":
                login()
            check()
    except httpx.HTTPStatusError as e:
        raise SystemExit(f"{e.request.url.path} HTTP {e.response.status_code}") from None
    except (McpError, RuntimeError) as e:
        raise SystemExit(str(e)) from None
    except Exception as e:
        raise SystemExit(type(e).__name__) from None
