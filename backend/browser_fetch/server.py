"""Shop pages through headless Chromium, for shops that turn away the app's plain requests.

Runs in its own container (backend/Dockerfile.browser-fetch) on a network shared only with the
backend and its workers. The app sends a URL it has already checked is on a public host and
gets the page's HTML back after its scripts ran. Chromium presents itself as an ordinary desktop
Chrome of its own version, since some shops refuse a browser that says it is headless.

One page at a time, a fresh profile for each, and nothing kept. Standard library only: this
image has Python and Chromium, not the app's dependencies.

POST /image is the backup for a product photo whose host refused the app's own download: the
browser opens the photo's address and reads its bytes from its own cache over the DevTools pipe.
"""

import base64
import json
import logging
import os
import re
import select
import shutil
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

logger = logging.getLogger("browser_fetch")

CHROMIUM = os.environ.get("CHROMIUM_BIN", "chromium")
PORT = int(os.environ.get("BROWSER_FETCH_PORT", "8200"))
PARALLEL = int(os.environ.get("BROWSER_FETCH_PARALLEL", "1"))
MAX_URL = 2000
MAX_HTML = 4 * 1024 * 1024
MAX_TIMEOUT = 90
MAX_IMAGE = 15 * 1024 * 1024
IMAGE_TYPES = ("image/jpeg", "image/png", "image/webp")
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


# Read the photo again from its own page (same origin, so no CORS), asking only for the formats
# the app can open: Chromium's own Accept lists JPEG XL first, which e.g. ASOS then serves.
READ_IMAGE = """(async () => {
  const r = await fetch(location.href, {
    cache: 'no-store',
    credentials: 'include',
    headers: {Accept: 'image/webp,image/jpeg,image/png'},
  });
  const type = (r.headers.get('content-type') || '').split(';')[0].trim();
  if (!r.ok) return {status: r.status, type};
  const bytes = new Uint8Array(await r.arrayBuffer());
  if (bytes.length > MAX_IMAGE) return {status: 413, type};
  let text = '';
  for (let i = 0; i < bytes.length; i += 32768)
    text += String.fromCharCode.apply(null, bytes.subarray(i, i + 32768));
  return {status: r.status, type, data: btoa(text)};
})()""".replace("MAX_IMAGE", str(MAX_IMAGE))


class DevTools:
    """Chromium's DevTools protocol over --remote-debugging-pipe (fd 3 in, fd 4 out)."""

    def __init__(self, write_fd: int, read_fd: int, deadline: float):
        self.write_fd, self.read_fd, self.deadline = write_fd, read_fd, deadline
        self.buffer = b""
        self.next_id = 0

    def call(self, method: str, params: dict | None = None, session: str | None = None) -> dict:
        self.next_id += 1
        message = {"id": self.next_id, "method": method, "params": params or {}}
        if session:
            message["sessionId"] = session
        os.write(self.write_fd, json.dumps(message).encode() + b"\0")
        while True:
            reply = self._read()
            if reply.get("id") == self.next_id:
                if "error" in reply:
                    raise FetchError(502, f"{method}: {reply['error'].get('message')}")
                return reply.get("result", {})

    def _read(self) -> dict:
        while b"\0" not in self.buffer:
            left = self.deadline - time.monotonic()
            if left <= 0:
                raise FetchError(504, "the photo took too long")
            ready, _, _ = select.select([self.read_fd], [], [], left)
            if not ready:
                continue
            chunk = os.read(self.read_fd, 1 << 20)
            if not chunk:
                raise FetchError(502, "chromium closed the pipe")
            self.buffer += chunk
            if len(self.buffer) > 3 * MAX_IMAGE:
                raise FetchError(502, "reply too large")
        message, self.buffer = self.buffer.split(b"\0", 1)
        return json.loads(message)


def image_command(profile_dir: str, agent: str) -> list[str]:
    command = build_command("about:blank", profile_dir, agent)
    keep = [
        a for a in command if a not in ("--dump-dom", "about:blank") and "virtual-time" not in a
    ]
    return [*keep, "--remote-debugging-pipe", "about:blank"]


def fetch_image(url: str, timeout: int, agent: str) -> tuple[bytes, str]:
    """The photo at url as (bytes, content type), read in Chromium; raises FetchError."""
    if not _slots.acquire(timeout=timeout):
        raise FetchError(503, "busy")
    deadline = time.monotonic() + timeout
    profile_dir = tempfile.mkdtemp(prefix="image-")
    to_chrome_r, to_chrome_w = os.pipe()
    from_chrome_r, from_chrome_w = os.pipe()

    def wire_pipe() -> None:  # in the child: Chromium reads fd 3 and writes fd 4
        # Through spare numbers first, in case either pipe end already sits on 3 or 4.
        os.dup2(to_chrome_r, 100)
        os.dup2(from_chrome_w, 101)
        os.dup2(100, 3)
        os.dup2(101, 4)

    process = None
    try:
        process = subprocess.Popen(
            image_command(profile_dir, agent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            preexec_fn=wire_pipe,
            pass_fds=(3, 4),
        )
        os.close(to_chrome_r)
        os.close(from_chrome_w)
        to_chrome_r = from_chrome_w = -1
        tools = DevTools(to_chrome_w, from_chrome_r, deadline)
        target = tools.call("Target.createTarget", {"url": "about:blank"})["targetId"]
        session = tools.call("Target.attachToTarget", {"targetId": target, "flatten": True})[
            "sessionId"
        ]
        navigated = tools.call("Page.navigate", {"url": url}, session)
        if navigated.get("errorText"):
            raise FetchError(502, navigated["errorText"])
        while True:
            state = tools.call(
                "Runtime.evaluate",
                {"expression": "document.readyState", "returnByValue": True},
                session,
            )
            if state.get("result", {}).get("value") == "complete":
                break
            time.sleep(0.25)
        read = tools.call(
            "Runtime.evaluate",
            {"expression": READ_IMAGE, "awaitPromise": True, "returnByValue": True},
            session,
        )
        value = read.get("result", {}).get("value") or {}
        status, content_type = value.get("status"), value.get("type")
        if status != 200 or "data" not in value:
            raise FetchError(502, f"the photo answered {status}")
        if content_type not in IMAGE_TYPES:
            raise FetchError(415, f"not a photo: {content_type}")
        return base64.b64decode(value["data"]), content_type
    finally:
        for fd in (to_chrome_r, to_chrome_w, from_chrome_r, from_chrome_w):
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
        if process is not None:
            process.kill()
            process.wait()
        _slots.release()
        shutil.rmtree(profile_dir, ignore_errors=True)


def read_request(handler: BaseHTTPRequestHandler) -> tuple[str, int]:
    length = int(handler.headers.get("Content-Length") or 0)
    if not 0 < length <= 10_000:
        raise FetchError(400, "bad request")
    request = json.loads(handler.rfile.read(length))
    if not isinstance(request, dict):
        raise FetchError(400, "bad request")
    url = check_url(request.get("url"))
    timeout = request.get("timeout", 45)
    if not isinstance(timeout, int) or not 5 <= timeout <= MAX_TIMEOUT:
        raise FetchError(400, "bad timeout")
    return url, timeout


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
        if self.path == "/image":
            self._image()
            return
        if self.path != "/fetch":
            self._send(404, {"error": "not found"})
            return
        try:
            url, timeout = read_request(self)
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

    def _image(self) -> None:
        try:
            url, timeout = read_request(self)
            data, content_type = fetch_image(url, timeout, self.agent)
        except FetchError as e:
            logger.warning("Photo failed (%s): %s", e.status, e)
            self._send(e.status, {"error": str(e)})
            return
        except (ValueError, json.JSONDecodeError):
            self._send(400, {"error": "bad request"})
            return
        logger.info("Fetched a photo from %s (%d bytes)", urlsplit(url).hostname, len(data))
        self._send(
            200, {"data": base64.b64encode(data).decode("ascii"), "content_type": content_type}
        )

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
