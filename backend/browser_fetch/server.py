"""Shop pages through headless Chromium, for shops that turn away the app's plain requests.

Runs in its own container (backend/Dockerfile.browser-fetch) on a network shared only with the
backend and its workers. The app sends a URL it has already checked is on a public host and
gets the page's HTML back after its scripts ran. Chromium presents itself as an ordinary desktop
Chrome of its own version, since some shops refuse a browser that says it is headless.

One page at a time, a fresh profile for each, and nothing kept. Standard library only: this
image has Python and Chromium, not the app's dependencies.
"""

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

logger = logging.getLogger("browser_fetch")

CHROMIUM = os.environ.get("CHROMIUM_BIN", "chromium")
PORT = int(os.environ.get("BROWSER_FETCH_PORT", "8200"))
PARALLEL = int(os.environ.get("BROWSER_FETCH_PARALLEL", "1"))
MAX_URL = 2000
MAX_HTML = 4 * 1024 * 1024
MAX_TIMEOUT = 90
# Let the page's scripts run this long (in the page's own clock) before the DOM is read.
SCRIPT_TIME_MS = 15000
# The stack's own containers: never reachable from a page, whatever it links to.
BLOCKED_HOSTS = os.environ.get(
    "BROWSER_FETCH_BLOCKED_HOSTS",
    "localhost,backend,worker,image-worker,frontend,nginx,postgres,redis,claude-search,"
    "browser-fetch,wardrobe_*",
)

_slots = threading.BoundedSemaphore(PARALLEL)


class FetchError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def chrome_major(version_text: str) -> str:
    """'Chromium 124.0.6367.207 built on Debian' -> '124'."""
    match = re.search(r"(\d+)\.\d+\.\d+\.\d+", version_text)
    return match.group(1) if match else "124"


def user_agent(major: str) -> str:
    return (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        f"(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
    )


def resolver_rules(blocked: str) -> str:
    return ", ".join(f"MAP {host.strip()} ~NOTFOUND" for host in blocked.split(",") if host.strip())


def check_url(url: object) -> str:
    """url as a plain absolute http(s) URL; raises FetchError(400) otherwise."""
    if not isinstance(url, str) or not url or len(url) > MAX_URL or any(c.isspace() for c in url):
        raise FetchError(400, "bad url")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or "@" in parts.netloc:
        raise FetchError(400, "bad url")
    return url


def build_command(url: str, profile_dir: str, agent: str) -> list[str]:
    return [
        CHROMIUM,
        "--headless=new",
        # The container is the boundary: no capabilities for Chromium's own sandbox.
        "--no-sandbox",
        "--disable-gpu",
        "--disable-dev-shm-usage",
        "--disable-extensions",
        "--no-first-run",
        "--disable-blink-features=AutomationControlled",
        f"--user-agent={agent}",
        "--lang=en-GB",
        "--window-size=1366,900",
        f"--user-data-dir={profile_dir}",
        f"--host-resolver-rules={resolver_rules(BLOCKED_HOSTS)}",
        f"--virtual-time-budget={SCRIPT_TIME_MS}",
        "--dump-dom",
        url,
    ]


def fetch(url: str, timeout: int, agent: str) -> str:
    """The page's HTML after its scripts ran; raises FetchError."""
    if not _slots.acquire(timeout=timeout):
        raise FetchError(503, "busy")
    profile_dir = tempfile.mkdtemp(prefix="page-")
    try:
        result = subprocess.run(
            build_command(url, profile_dir, agent),
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise FetchError(504, "the page took too long") from None
    finally:
        _slots.release()
        shutil.rmtree(profile_dir, ignore_errors=True)
    html = result.stdout[:MAX_HTML].decode("utf-8", errors="replace")
    if result.returncode != 0 or not html.strip():
        raise FetchError(502, f"chromium exited {result.returncode}")
    return html


class Handler(BaseHTTPRequestHandler):
    agent = user_agent("124")

    def _send(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send(200, {"status": "ok"})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self) -> None:
        if self.path != "/fetch":
            self._send(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= 10_000:
                raise FetchError(400, "bad request")
            request = json.loads(self.rfile.read(length))
            if not isinstance(request, dict):
                raise FetchError(400, "bad request")
            url = check_url(request.get("url"))
            timeout = request.get("timeout", 45)
            if not isinstance(timeout, int) or not 5 <= timeout <= MAX_TIMEOUT:
                raise FetchError(400, "bad timeout")
            html = fetch(url, timeout, self.agent)
        except FetchError as e:
            logger.warning("Fetch failed (%s): %s", e.status, e)
            self._send(e.status, {"error": str(e)})
            return
        except (ValueError, json.JSONDecodeError):
            self._send(400, {"error": "bad request"})
            return
        logger.info("Fetched %s (%d bytes)", urlsplit(url).hostname, len(html))
        self._send(200, {"html": html})

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    version = subprocess.run([CHROMIUM, "--version"], capture_output=True, text=True).stdout
    Handler.agent = user_agent(chrome_major(version))
    logger.info("browser-fetch on :%d with %s", PORT, version.strip())
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
