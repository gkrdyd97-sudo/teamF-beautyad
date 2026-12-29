import unittest
from unittest.mock import patch

import httpx

from app.video import oauth
from app.video.service import HiggsfieldMcp, McpError


class OAuthTest(unittest.TestCase):
    @patch("app.video.oauth.load", return_value={"expires": 1e11, "access_token": "fake"})
    def test_cached_token(self, load):
        self.assertEqual(oauth.access_token(), "fake")

    @patch("app.video.oauth.save")
    @patch("app.video.oauth.httpx.post")
    @patch("app.video.oauth.load", return_value={"client_id": "app", "refresh_token": "old"})
    def test_refresh_rotation(self, load, post, save):
        post.return_value = httpx.Response(200, request=httpx.Request("POST", "https://example.com"),
            json={"access_token": "new", "refresh_token": "next", "expires_in": 3600})
        self.assertEqual(oauth.access_token(), "new")
        self.assertEqual(post.call_args.kwargs["data"]["grant_type"], "refresh_token")
        self.assertEqual(save.call_args.args[0]["refresh_token"], "next")

    def test_auth_failure_stops_before_submit(self):
        with httpx.Client(transport=httpx.MockTransport(lambda _: self.fail("unexpected request"))) as client:
            mcp = HiggsfieldMcp(client, token_provider=unittest.mock.Mock(side_effect=RuntimeError))
            with self.assertRaisesRegex(McpError, "AUTH_LOGIN_REQUIRED"):
                mcp.call_tool("generate_video", {})
