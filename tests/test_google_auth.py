"""Google 갱신 토큰 공급자. 실제 Google에 접속하지 않는다(httpx.MockTransport)."""
import os
import unittest
from unittest.mock import patch

import httpx

from app.integrations.google_auth import RefreshingToken, google_token_provider, refresh_configured
from app.integrations.service import ExternalPublication

ENV = {"GOOGLE_CLIENT_ID": "cid", "GOOGLE_CLIENT_SECRET": "secret", "GOOGLE_REFRESH_TOKEN": "refresh-1"}


class RefreshingTokenTest(unittest.TestCase):
    def setUp(self):
        self.calls, self.now = [], [1000.0]

    def provider(self, *replies):
        replies = list(replies)
        def handle(req):
            self.calls.append(dict(httpx.QueryParams(req.content.decode())))
            return replies.pop(0)
        client = httpx.Client(transport=httpx.MockTransport(handle))
        return RefreshingToken("cid", "secret", "refresh-1", client=client, clock=lambda: self.now[0])

    def test_refreshes_once_and_again_only_near_expiry(self):
        token = self.provider(httpx.Response(200, json={"access_token": "a1", "expires_in": 3600}),
                              httpx.Response(200, json={"access_token": "a2", "expires_in": 3600}))
        self.assertEqual((token(), token()), ("a1", "a1"))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0], {"client_id": "cid", "client_secret": "secret",
                                         "refresh_token": "refresh-1", "grant_type": "refresh_token"})
        self.now[0] += 3600 - 60   # 만료 2분 전 여유 안쪽
        self.assertEqual(token(), "a2")
        self.assertEqual(len(self.calls), 2)

    def test_revoked_refresh_token_gives_empty_token_and_error_name_only(self):
        token = self.provider(httpx.Response(400, json={"error": "invalid_grant", "error_description": "expired"}))
        self.assertEqual(token(), "")
        self.assertEqual(token.last_error, "invalid_grant")
        self.assertNotIn("refresh-1", token.last_error)

    def test_transport_error_gives_empty_token(self):
        def boom(req): raise httpx.ConnectError("down")
        token = RefreshingToken("cid", "secret", "r", client=httpx.Client(transport=httpx.MockTransport(boom)))
        self.assertEqual(token(), "")
        self.assertEqual(token.last_error, "ConnectError")

    def test_env_selects_refresh_or_access_token(self):
        self.assertTrue(refresh_configured(ENV))
        self.assertIsInstance(google_token_provider(ENV), RefreshingToken)
        partial = {**ENV, "GOOGLE_REFRESH_TOKEN": " ", "GOOGLE_ACCESS_TOKEN": "static"}
        self.assertFalse(refresh_configured(partial))
        self.assertEqual(google_token_provider(partial)(), "static")

    def test_publication_from_env_uses_refreshing_provider(self):
        env = {**ENV, "GOOGLE_DRIVE_FOLDER_ID": "folder", "GOOGLE_SHEETS_ID": "sheet",
               "SLACK_TEST_CHANNEL_ID": "C1", "SLACK_BOT_TOKEN": "x"}
        with patch.dict(os.environ, env, clear=True):
            pub = ExternalPublication.from_env()
        try:
            self.assertIsInstance(pub.google_token, RefreshingToken)
        finally:
            pub.close()
