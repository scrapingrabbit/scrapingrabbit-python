"""Run: python -m unittest discover -s tests

Runs the real client against a fake API on a local port. Checks that the key goes in the header (never the URL), that
parameters reach the API, that errors carry their code, and that rate limits are retried but other refusals are not.
KeyTests checks which keys a client takes and that no error text repeats one.
"""
import asyncio
import json
import os
import threading
import traceback
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx

from scrapingrabbit import AsyncScrapingRabbit, ScrapingRabbit, ScrapingRabbitError
from scrapingrabbit.client import _wait_for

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

    def test_waits_exactly_as_long_as_the_api_says_or_gives_up(self):
        for status in (429, 502, 503):
            for retry_after, expected in ((0.0, 0.0), (5.0, 5.0), (60.0, 60.0), (61.0, None), (600.0, None), (None, 2.0)):
                error = ScrapingRabbitError("busy", "X", status, retry_after)
                self.assertEqual(_wait_for(error, 1), expected, (status, retry_after))
        self.assertIsNone(_wait_for(ScrapingRabbitError("no", "X", 402, 5.0), 0))

    def test_no_key_is_a_clear_error(self):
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


KEY = "sr_live_not-a-real-key-0123456789"  # made up
CLIENTS = (ScrapingRabbit, AsyncScrapingRabbit)


class KeyHandler(BaseHTTPRequestHandler):
    """/v1 answers, /moved/<status> redirects to the second server, /echo repeats the key in its error."""

    seen = []
    elsewhere = ""

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.seen.append(self.headers.get("x-api-key"))
        status, headers, body = 200, {}, {"success": True, "data": {"ok": 1}}
        if self.path.startswith("/moved/"):
            status, headers, body = int(self.path.split("/")[2]), {"location": f"{self.elsewhere}/v1"}, {}
        elif self.path.startswith("/echo"):
            status, body = 400, {"success": False, "code": f"BAD {self.seen[-1]}", "message": f"No such key: {self.seen[-1]}"}
        payload = b"" if status in range(300, 400) else json.dumps(body).encode()
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("content-length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class OtherHandler(KeyHandler):
    seen = []


def call(kind, key, base_url, transport=None):
    """One call with a new client of the given class."""
    if kind is ScrapingRabbit:
        with ScrapingRabbit(key, base_url=base_url, max_retries=0) as client:
            if transport:
                client._http = httpx.Client(base_url=base_url, headers=client._http.headers, transport=transport)
            return client.account_credits()

    async def run():
        async with AsyncScrapingRabbit(key, base_url=base_url, max_retries=0) as client:
            if transport:
                client._http = httpx.AsyncClient(base_url=base_url, headers=client._http.headers, transport=transport)
            return await client.account_credits()

    return asyncio.run(run())


class KeyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.servers = [HTTPServer(("127.0.0.1", 0), handler) for handler in (KeyHandler, OtherHandler)]
        cls.url, KeyHandler.elsewhere = (f"http://127.0.0.1:{server.server_port}" for server in cls.servers)
        for server in cls.servers:
            threading.Thread(target=server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        for server in cls.servers:
            server.shutdown()
            server.server_close()

    def setUp(self):
        KeyHandler.seen.clear()
        OtherHandler.seen.clear()

    def refused(self, *args, **kwargs):
        """The ScrapingRabbitError of a call, after checking that neither it nor its traceback holds the key."""
        with self.assertRaises(ScrapingRabbitError) as caught:
            call(*args, **kwargs)
        error = caught.exception
        for text in (str(error), repr(error), error.message, error.code, "".join(traceback.format_exception(type(error), error, None))):
            self.assertNotIn(KEY, text)
            self.assertNotIn("second-half", text)
        return error

    def test_white_space_around_the_key_is_ignored(self):
        for kind in CLIENTS:
            for key in (f"{KEY}\n", f"  {KEY}\r\n", f"\t{KEY} "):
                self.assertEqual(call(kind, key, self.url), {"ok": 1})
                self.assertEqual(KeyHandler.seen[-1], KEY)
            self.assertEqual(self.refused(kind, " \n ", self.url).code, "MISSING_API_KEY")

    def test_the_key_of_the_environment_is_checked_too(self):
        saved = os.environ.get("SCRAPINGRABBIT_API_KEY")
        try:
            for kind in CLIENTS:
                os.environ["SCRAPINGRABBIT_API_KEY"] = f"{KEY}\n"
                self.assertEqual(call(kind, None, self.url), {"ok": 1})
                os.environ["SCRAPINGRABBIT_API_KEY"] = f"{KEY}\nsecond-half"
                self.assertEqual(self.refused(kind, None, self.url).code, "INVALID_API_KEY")
        finally:
            os.environ.pop("SCRAPINGRABBIT_API_KEY", None)
            if saved is not None:
                os.environ["SCRAPINGRABBIT_API_KEY"] = saved

    def test_a_key_with_a_character_no_key_has_is_refused_when_the_client_is_made(self):
        for kind in CLIENTS:
            for broken in ("\n", "\r\n", "\0", "\x7f", " ", "\u201d", "\u200b", "\u00e9"):
                with self.assertRaises(ScrapingRabbitError) as caught:
                    kind(f"{KEY}{broken}second-half", base_url=self.url)
                self.assertEqual(caught.exception.code, "INVALID_API_KEY")
                self.assertNotIn(KEY, str(caught.exception))
                self.assertNotIn("second-half", str(caught.exception))
        self.assertEqual(KeyHandler.seen, [])

    def test_no_error_text_holds_the_key(self):
        for kind in CLIENTS:
            self.assertEqual(str(self.refused(kind, KEY, f"{self.url}/echo")), "BAD [key]: No such key: [key]")

            for raised in (httpx.LocalProtocolError, httpx.TooManyRedirects, ValueError):
                def fail(request, raised=raised):
                    try:
                        raise RuntimeError(f"inner {request.headers['x-api-key']}")
                    except RuntimeError as inner:
                        raise raised(f"Illegal header value {request.headers['x-api-key']}") from inner

                error = self.refused(kind, KEY, self.url, transport=httpx.MockTransport(fail))
                self.assertIn("Illegal header value [key]", str(error))
                self.assertIsNone(error.__cause__)
                self.assertIsNone(error.__context__)

    def test_an_error_without_the_key_keeps_its_cause(self):
        def fail(request):
            raise httpx.ConnectError("refused")

        for kind in CLIENTS:
            self.assertIsInstance(self.refused(kind, KEY, self.url, transport=httpx.MockTransport(fail)).__cause__, httpx.ConnectError)

    def test_no_frame_of_the_client_keeps_the_key(self):
        def refuse(request):
            return httpx.Response(401, json={"success": False, "code": "INVALID_API_KEY", "message": "Not valid."})

        def unreachable(request):
            raise httpx.ConnectError("refused")

        for kind in CLIENTS:
            for answer in (refuse, unreachable):
                frames = []
                try:  # not assertRaises, which drops the traceback
                    call(kind, KEY, self.url, transport=httpx.MockTransport(answer))
                except ScrapingRabbitError as error:
                    frames = [frame for frame, _ in traceback.walk_tb(error.__traceback__) if frame.f_code.co_filename.endswith(os.path.join("scrapingrabbit", "client.py"))]
                self.assertIn("_get", [frame.f_code.co_name for frame in frames])
                for frame in frames:
                    for name, value in frame.f_locals.items():
                        self.assertNotIn(KEY, repr(value), f"{frame.f_code.co_name}.{name}")

    def test_an_unrelated_error_stays_as_it_is_with_a_short_key(self):
        def fail(request):
            raise AssertionError("unrelated")

        for kind in CLIENTS:
            for key in ("test", "key", "client"):
                with self.assertRaises(AssertionError) as caught:
                    call(kind, key, self.url, transport=httpx.MockTransport(fail))
                self.assertIs(type(caught.exception), AssertionError)

    def test_a_key_given_as_bytes_still_works(self):
        for kind in CLIENTS:
            self.assertEqual(call(kind, KEY.encode(), self.url), {"ok": 1})
            self.assertEqual(KeyHandler.seen[-1], KEY)

    def test_a_redirect_is_not_followed(self):
        for kind in CLIENTS:
            for status in (301, 302, 303, 307, 308):
                error = self.refused(kind, KEY, f"{self.url}/moved/{status}")
                self.assertEqual((error.status, error.message), (status, f"HTTP {status}"))
        self.assertEqual(OtherHandler.seen, [])


if __name__ == "__main__":
    unittest.main()
