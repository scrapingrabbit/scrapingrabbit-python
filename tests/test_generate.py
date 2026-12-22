"""Run: python -m unittest discover -s tests

Checks scripts/generate.py on a small spec: the generated module must import, and a parameter whose API name is a
Python keyword (the calendar endpoints take `from`) must be callable and reach the API under its real name.
"""
import asyncio
import importlib.util
import os
import unittest

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "scripts", "generate.py")


def load_generator():
    module_spec = importlib.util.spec_from_file_location("generate", SCRIPT)
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    return module


def spec_with(*params):
    parameters = [{"name": name, "in": "query", "required": required, "description": name} for name, required in params]
    return {"paths": {"/calendar": {"get": {"operationId": "economicCalendar", "description": "Events.", "x-credits": 10, "parameters": parameters}}}}


def client_for(*params):
    namespace = {"__name__": "scrapingrabbit._methods", "__package__": "scrapingrabbit"}
    exec(compile(load_generator().render(spec_with(*params)), "_methods.py", "exec"), namespace)

    class Sync(namespace["SyncMethods"]):
        def _get(self, path, query):
            return path, query

    class Async(namespace["AsyncMethods"]):
        async def _get(self, path, query):
            return path, query

    return Sync(), Async(), namespace["ENDPOINTS"]


class GenerateTests(unittest.TestCase):
    def test_a_keyword_parameter_is_passed_with_a_trailing_underscore(self):
        client, _, _ = client_for(("to", False), ("from", False))
        self.assertEqual(client.economic_calendar(from_="2026-12-01", to="2026-12-02"), ("/calendar", {"to": "2026-12-02", "from": "2026-12-01"}))

    def test_a_keyword_parameter_also_works_under_its_api_name(self):
        # The LangChain, CrewAI, LlamaIndex, Haystack and LLM packages call client.method(**{api_name: value}).
        client, async_client, endpoints = client_for(("from", False), ("to", False))
        self.assertEqual([p["name"] for p in endpoints[0]["params"]], ["from", "to"])
        expected = ("/calendar", {"from": "2026-12-01", "to": None})
        self.assertEqual(client.economic_calendar(**{"from": "2026-12-01"}), expected)
        self.assertEqual(asyncio.run(async_client.economic_calendar(**{"from": "2026-12-01"})), expected)

    def test_unknown_or_repeated_arguments_are_still_refused(self):
        client, _, _ = client_for(("from", False), ("to", False))
        with self.assertRaises(TypeError):
            client.economic_calendar(untl="2026-12-02")
        with self.assertRaises(TypeError):
            client.economic_calendar("2026-12-01", **{"from": "2026-12-02"})

    def test_a_required_keyword_parameter_stops_the_generator(self):
        with self.assertRaises(SystemExit):
            load_generator().render(spec_with(("from", True)))


if __name__ == "__main__":
    unittest.main()
