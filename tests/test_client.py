"""Run: python -m unittest discover -s tests

Runs the real client against a fake API on a local port. Checks that the key goes in the header (never the URL), that
parameters reach the API, that errors carry their code, and that rate limits are retried but other refusals are not.
"""
import asyncio
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from scrapingrabbit import AsyncScrapingRabbit, ScrapingRabbit, ScrapingRabbitError

SEEN = []
LIMIT_LEFT = [0]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        SEEN.append({"path": self.path, "key": self.headers.get("x-api-key")})
        status, headers, body = 200, {}, {"success": True, "data": {"echo": self.path}}
        if "missing" in self.path:
            status, body = 404, {"success": False, "code": "UPSTREAM_NOT_FOUND", "message": "That video is no longer available."}
        elif "limited" in self.path and LIMIT_LEFT[0] > 0:
            LIMIT_LEFT[0] -= 1
            status, headers, body = 429, {"Retry-After": "0"}, {"success": False, "code": "RATE_LIMITED", "message": "Slow down."}
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("content-length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class ClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        cls.url = f"http://127.0.0.1:{cls.server.server_port}/v1"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        SEEN.clear()
        self.client = ScrapingRabbit("sr_live_testkey", base_url=self.url)

    def test_key_in_header_params_in_query_and_data_returned(self):
        data = self.client.youtube_transcript(url="https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertTrue(data["echo"].startswith("/v1/youtube/transcript?url=https%3A%2F%2Fwww.youtube.com"))
        self.assertEqual(SEEN[-1]["key"], "sr_live_testkey")
        self.assertNotIn("sr_live_testkey", SEEN[-1]["path"])

    def test_optional_parameter_is_sent_only_when_given(self):
        self.client.youtube_comment_extractor(url="abc")
        self.assertNotIn("next_page_token", SEEN[-1]["path"])
        self.client.youtube_comment_extractor(url="abc", next_page_token="tok%3D")
        self.assertIn("next_page_token=tok%253D", SEEN[-1]["path"])

    def test_api_refusal_raises_with_code_and_is_not_retried(self):
        with self.assertRaises(ScrapingRabbitError) as caught:
            self.client.youtube_transcript(url="missing0000")
        self.assertEqual(caught.exception.code, "UPSTREAM_NOT_FOUND")
        self.assertEqual(caught.exception.status, 404)
        self.assertEqual(len(SEEN), 1)

    def test_rate_limit_is_retried_then_succeeds(self):
        LIMIT_LEFT[0] = 2
        data = self.client.youtube_transcript(url="limited")
        self.assertIn("echo", data)
        self.assertEqual(len(SEEN), 3)

    def test_rate_limit_gives_up_after_max_retries(self):
        LIMIT_LEFT[0] = 10
        with self.assertRaises(ScrapingRabbitError) as caught:
            self.client.youtube_transcript(url="limited")
        self.assertEqual(caught.exception.code, "RATE_LIMITED")
        self.assertEqual(len(SEEN), 3)
        LIMIT_LEFT[0] = 0

    def test_no_key_is_a_clear_error(self):
        import os

        os.environ.pop("SCRAPINGRABBIT_API_KEY", None)
        with self.assertRaises(ScrapingRabbitError) as caught:
            ScrapingRabbit(base_url=self.url)
        self.assertEqual(caught.exception.code, "MISSING_API_KEY")

    def test_endpoints_metadata_matches_the_client_methods(self):
        import inspect

        from scrapingrabbit import ENDPOINTS

        self.assertGreater(len(ENDPOINTS), 0)
        client = ScrapingRabbit("sr_live_testkey", base_url=self.url)
        for endpoint in ENDPOINTS:
            method = getattr(client, endpoint["name"])
            # A parameter named after a Python keyword (`from`) is the argument `from_`, plus a **kwargs catch-all.
            signature = {
                name.rstrip("_"): argument
                for name, argument in inspect.signature(method).parameters.items()
                if argument.kind is not inspect.Parameter.VAR_KEYWORD
            }
            self.assertEqual(list(signature), [p["name"] for p in endpoint["params"] if p["required"]] + [p["name"] for p in endpoint["params"] if not p["required"]])
            for param in endpoint["params"]:
                self.assertEqual(signature[param["name"]].default is inspect.Parameter.empty, param["required"], param["name"])
            # The integration packages pass every parameter by its API name.
            method(**{param["name"]: "x" for param in endpoint["params"]})

    def test_version_comes_from_the_package_metadata(self):
        import scrapingrabbit
        from importlib.metadata import version

        self.assertEqual(scrapingrabbit.__version__, version("scrapingrabbit"))

    def test_default_timeout_outlasts_the_slowest_gateway_route(self):
        # Slow routes may take up to 70 s at the gateway; a shorter client timeout would hide the API's own answer.
        for client in (ScrapingRabbit("sr_live_testkey", base_url=self.url), AsyncScrapingRabbit("sr_live_testkey", base_url=self.url)):
            self.assertGreater(client._http.timeout.read, 70)

    def test_network_failure_is_a_scrapingrabbit_error(self):
        client = ScrapingRabbit("sr_live_testkey", base_url="http://127.0.0.1:1/v1", max_retries=0)
        with self.assertRaises(ScrapingRabbitError) as caught:
            client.youtube_transcript(url="abc")
        self.assertEqual(caught.exception.code, "NETWORK_ERROR")

    def test_async_client_has_the_same_behaviour(self):
        async def run():
            async with AsyncScrapingRabbit("sr_live_testkey", base_url=self.url) as client:
                data = await client.youtube_transcript(url="abc")
                with self.assertRaises(ScrapingRabbitError):
                    await client.youtube_transcript(url="missing0000")
                return data

        self.assertIn("echo", asyncio.run(run()))


if __name__ == "__main__":
    unittest.main()
