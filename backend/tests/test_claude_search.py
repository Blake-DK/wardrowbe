"""The CLI search path: the claude-search service and the app's fallback to the API."""

import json
import subprocess
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import httpx
import pytest

from app.services import photo_search
from app.services.photo_search import find_candidates
from app.services.shop_search import find_products
from claude_search import server
from tests.test_photo_search import CANDIDATE, _active_settings, _client, _reply

SCHEMA = {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]}


def _request(**fields):
    return {
        "system": "Find it.",
        "schema": SCHEMA,
        "content": [{"type": "text", "text": "a red tee", "cache_control": {"type": "ephemeral"}}],
        **fields,
    }


def _stdout(*events):
    return "\n".join(json.dumps(e) for e in events).encode()


SUCCESS = {
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "num_turns": 3,
    "structured_output": {"a": "b"},
    "usage": {"input_tokens": 4, "cache_read_input_tokens": 100, "output_tokens": 20},
}


class TestServerCommand:
    def test_tools_are_only_web_search_and_fetch_without_settings_or_mcp(self):
        command = server.build_command(_request(model="opus"))
        assert "--tools=WebSearch,WebFetch" in command
        assert "--permission-mode=dontAsk" in command
        assert "--strict-mcp-config" in command
        assert "--setting-sources=" in command
        assert "--model=opus" in command
        assert "--system-prompt=Find it." in command
        assert f"--json-schema={json.dumps(SCHEMA)}" in command
        start = command.index("--allowedTools") + 1
        assert command[start : start + 2] == ["WebSearch", "WebFetch"]

    def test_sites_limit_fetches_to_those_domains_and_their_subdomains(self):
        command = server.build_command(_request(sites=["next.co.uk"]))
        assert "WebFetch(domain:next.co.uk)" in command
        assert "WebFetch(domain:*.next.co.uk)" in command
        assert "WebFetch" not in command

    @pytest.mark.parametrize(
        "fields",
        [
            {"model": "opus --dangerously"},
            {"sites": ["next.co.uk) Bash("]},
            {"sites": "next.co.uk"},
            {"max_turns": 0},
            {"schema": "{}"},
        ],
    )
    def test_bad_requests_are_refused(self, fields):
        with pytest.raises(server.SearchError) as caught:
            server.build_command(_request(**fields))
        assert caught.value.status == 400

    def test_the_message_goes_in_without_cache_markers(self):
        message = json.loads(server.stdin_message(_request()))
        assert message["type"] == "user"
        assert message["message"]["content"] == [{"type": "text", "text": "a red tee"}]


class TestServerResult:
    def test_success_gives_the_structured_output_and_token_counts(self):
        answer = server.parse_result(_stdout({"type": "system"}, SUCCESS).decode())
        assert answer == {
            "output": {"a": "b"},
            "turns": 3,
            "input_tokens": 104,
            "output_tokens": 20,
        }

    @pytest.mark.parametrize(
        "result",
        [
            {**SUCCESS, "is_error": True, "result": "usage limit reached"},
            {**SUCCESS, "subtype": "error_max_turns"},
            {**SUCCESS, "structured_output": None},
        ],
    )
    def test_any_failure_is_an_error(self, result):
        with pytest.raises(server.SearchError) as caught:
            server.parse_result(_stdout(result).decode())
        assert caught.value.status == 502

    def test_no_result_event_is_an_error(self):
        with pytest.raises(server.SearchError):
            server.parse_result("not json\n")

    def test_a_run_past_its_timeout_is_a_504(self, monkeypatch):
        def slow(*args, **kwargs):
            raise subprocess.TimeoutExpired("claude", 1)

        monkeypatch.setattr(server.subprocess, "run", slow)
        with pytest.raises(server.SearchError) as caught:
            server.run_search(_request(timeout=30))
        assert caught.value.status == 504

    def test_a_run_passes_the_message_and_an_empty_directory(self, monkeypatch):
        seen = {}

        def run(command, **kwargs):
            seen.update(kwargs)
            return subprocess.CompletedProcess(command, 0, stdout=_stdout(SUCCESS))

        monkeypatch.setattr(server.subprocess, "run", run)
        assert server.run_search(_request())["output"] == {"a": "b"}
        assert json.loads(seen["input"])["message"]["content"][0]["text"] == "a red tee"
        assert seen["cwd"] and seen["timeout"] <= 240


class TestServerHttp:
    @pytest.fixture
    def url(self, monkeypatch):
        monkeypatch.setattr(server, "run_search", lambda request: {"output": request["system"]})
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
        httpd.shutdown()

    def _post(self, url, body: bytes):
        request = urllib.request.Request(f"{url}/search", data=body, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_search_and_health(self, url):
        assert self._post(url, json.dumps(_request()).encode()) == (200, {"output": "Find it."})
        with urllib.request.urlopen(f"{url}/health", timeout=5) as response:
            assert response.status == 200

    def test_a_body_that_is_not_json_is_a_400(self, url):
        status, body = self._post(url, b"nope")
        assert status == 400 and "JSON" in body["error"]


def _cli_settings(**overrides):
    return _active_settings(
        photo_search_backend="cli", claude_search_url="http://claude-search:8100", **overrides
    )


@pytest.fixture
def service(monkeypatch):
    """Points the app's HTTP client at a fake claude-search; returns the requests it got."""
    calls = []
    answer = {"status": 200, "body": {"output": {"candidates": [CANDIDATE]}, "turns": 2}}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        if answer["status"] == "down":
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(answer["status"], json=answer["body"])

    real = httpx.AsyncClient
    monkeypatch.setattr(
        photo_search.httpx,
        "AsyncClient",
        lambda **kwargs: real(transport=httpx.MockTransport(handler), **kwargs),
    )
    return calls, answer


class TestCliBackend:
    @pytest.mark.asyncio
    async def test_the_cli_answers_and_the_api_is_not_called(self, service):
        calls, _ = service
        client, create = _client()

        candidates = await find_candidates(client, _cli_settings(), "- brand: Acme", "QUJD")

        assert [c.product_name for c in candidates] == ["Acme Logo Tee"]
        create.assert_not_awaited()
        sent = calls[0]
        assert sent["model"] == "sonnet" and sent["sites"] == [] and sent["timeout"] == 240
        assert sent["max_turns"] == 25
        assert sent["content"][0]["type"] == "image"
        assert sent["schema"]["required"] == ["candidates"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", [502, 503, "down"])
    async def test_a_failed_cli_search_falls_back_to_the_api(self, service, status):
        _, answer = service
        answer["status"], answer["body"] = status, {"error": "usage limit reached"}
        client, create = _client(_reply({"candidates": [CANDIDATE]}))

        candidates = await find_candidates(client, _cli_settings(), "-", "QUJD")

        assert [c.product_name for c in candidates] == ["Acme Logo Tee"]
        create.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_the_api_backend_never_calls_the_service(self, service):
        calls, _ = service
        client, create = _client(_reply({"candidates": []}))
        await find_candidates(client, _active_settings(photo_search_backend="api"), "-", "QUJD")
        assert calls == [] and create.await_count == 1

    @pytest.mark.asyncio
    async def test_find_one_keeps_only_products_on_the_listed_shops(self, service):
        calls, answer = service
        urls = {
            "A": "https://www.next.co.uk/a",
            "B": "https://next.co.uk.evil.example/b",
            "C": "https://shop.example.com/c",
        }
        products = [{"name": name, "product_page_url": url} for name, url in urls.items()]
        answer["body"] = {"output": {"products": products}}
        client, _ = _client()
        settings = _cli_settings(shop_search_sites="next.co.uk")

        products = await find_products(client, settings, "- wanted: chinos")

        assert [p.name for p in products] == ["A"]
        assert calls[0]["sites"] == ["next.co.uk"]
