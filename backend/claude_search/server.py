"""Web search through the Claude Code CLI, for photo matching and "Find one".

Runs in its own container (backend/Dockerfile.claude-search), signed in with the
CLAUDE_CODE_OAUTH_TOKEN of a Claude plan, so its searches use that plan instead of API credit.
The CLI gets only WebSearch and WebFetch (with sites: WebFetch on those sites only), no file,
shell or MCP tools, and an empty working directory. The app falls back to the API whenever this
service fails, so every error here is an HTTP error, never a partial answer.

Standard library only: this image has Python and the CLI, not the app's dependencies.
"""

import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

logger = logging.getLogger("claude_search")

CLAUDE = os.environ.get("CLAUDE_BIN", "claude")
PORT = int(os.environ.get("CLAUDE_SEARCH_PORT", "8100"))
# Searches at once; more wait their turn (and count that wait against their timeout).
PARALLEL = int(os.environ.get("CLAUDE_SEARCH_PARALLEL", "2"))
MAX_BODY = 20 * 1024 * 1024
MAX_TIMEOUT = 600
MODEL = re.compile(r"^[a-z0-9.\-]{1,40}$")
DOMAIN = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")

_slots = threading.BoundedSemaphore(PARALLEL)


class SearchError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _strip_cache(block: Any) -> Any:
    if isinstance(block, dict):
        return {k: v for k, v in block.items() if k != "cache_control"}
    return block


def build_command(request: dict) -> list[str]:
    """The CLI command for one search; raises SearchError(400) on a bad request."""
    model = request.get("model") or "sonnet"
    sites = request.get("sites") or []
    max_turns = request.get("max_turns", 12)
    system = request.get("system")
    schema = request.get("schema")
    if not isinstance(model, str) or not MODEL.match(model):
        raise SearchError(400, "bad model")
    if not isinstance(sites, list) or not all(
        isinstance(s, str) and DOMAIN.match(s) for s in sites
    ):
        raise SearchError(400, "bad sites")
    if not isinstance(max_turns, int) or not 1 <= max_turns <= 30:
        raise SearchError(400, "bad max_turns")
    if not isinstance(system, str) or not isinstance(schema, dict):
        raise SearchError(400, "system and schema are required")
    fetch = (
        [rule for s in sites for rule in (f"WebFetch(domain:{s})", f"WebFetch(domain:*.{s})")]
        if sites
        else ["WebFetch"]
    )
    return [
        CLAUDE,
        "-p",
        "--input-format=stream-json",
        "--output-format=stream-json",
        "--verbose",
        "--tools=WebSearch,WebFetch",
        "--allowedTools",
        "WebSearch",
        *fetch,
        "--permission-mode=dontAsk",
        "--strict-mcp-config",
        "--setting-sources=",
        "--no-session-persistence",
        "--disable-slash-commands",
        f"--model={model}",
        f"--max-turns={max_turns}",
        f"--system-prompt={system}",
        f"--json-schema={json.dumps(schema)}",
    ]


def stdin_message(request: dict) -> bytes:
    content = request.get("content")
    if not isinstance(content, list) or not content:
        raise SearchError(400, "content is required")
    message = {
        "type": "user",
        "message": {"role": "user", "content": [_strip_cache(b) for b in content]},
    }
    return (json.dumps(message) + "\n").encode()


def parse_result(stdout: str) -> dict:
    """The CLI's final result event as {"output": ..., "usage": ...}; SearchError otherwise."""
    result = None
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("type") == "result":
            result = event
    if result is None:
        raise SearchError(502, "the CLI gave no result")
    if result.get("is_error") or result.get("subtype") != "success":
        detail = str(result.get("result") or result.get("subtype"))[:300]
        raise SearchError(502, f"the CLI search failed: {detail}")
    output = result.get("structured_output")
    if output is None:
        raise SearchError(502, "the CLI gave no structured output")
    usage = result.get("usage") or {}
    return {
        "output": output,
        "turns": result.get("num_turns"),
        "input_tokens": sum(
            usage.get(k) or 0
            for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
        ),
        "output_tokens": usage.get("output_tokens") or 0,
    }


def run_search(request: dict) -> dict:
    command = build_command(request)
    stdin = stdin_message(request)
    timeout = request.get("timeout", 240)
    if not isinstance(timeout, int) or not 10 <= timeout <= MAX_TIMEOUT:
        raise SearchError(400, "bad timeout")
    deadline = time.monotonic() + timeout
    if not _slots.acquire(timeout=timeout):
        raise SearchError(503, "every search slot stayed busy")
    try:
        remaining = deadline - time.monotonic()
        if remaining < 10:
            raise SearchError(504, "no time left after waiting for a slot")
        with tempfile.TemporaryDirectory() as empty:
            try:
                done = subprocess.run(
                    command,
                    input=stdin,
                    capture_output=True,
                    cwd=empty,
                    timeout=remaining,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise SearchError(504, "the CLI search timed out") from exc
        if done.returncode != 0 and not done.stdout:
            raise SearchError(502, f"the CLI exited with {done.returncode}")
        return parse_result(done.stdout.decode(errors="replace"))
    finally:
        _slots.release()


class Handler(BaseHTTPRequestHandler):
    def _reply(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._reply(200, {"ok": True})
        else:
            self._reply(404, {"error": "not found"})

    def do_POST(self) -> None:
        if self.path != "/search":
            self._reply(404, {"error": "not found"})
            return
        started = time.monotonic()
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= MAX_BODY:
                raise SearchError(413, "body missing or too large")
            try:
                request = json.loads(self.rfile.read(length))
            except json.JSONDecodeError as exc:
                raise SearchError(400, "body is not JSON") from exc
            if not isinstance(request, dict):
                raise SearchError(400, "body is not an object")
            answer = run_search(request)
        except SearchError as exc:
            logger.warning("search failed after %.0fs: %s", time.monotonic() - started, exc)
            self._reply(exc.status, {"error": str(exc)})
            return
        logger.info(
            "search done in %.0fs, %s turns, %s tokens in, %s out",
            time.monotonic() - started,
            answer.get("turns"),
            answer.get("input_tokens"),
            answer.get("output_tokens"),
        )
        self._reply(200, answer)

    def log_message(self, format: str, *args: Any) -> None:
        pass  # one line per search is logged above; the access log adds nothing


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if not os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
        logger.warning("CLAUDE_CODE_OAUTH_TOKEN is not set: every search will fail")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
