"""A local site whose page fetches from a small API, for the network capture journeys of every browser driver."""

import contextlib
import http.server
import threading

import pytest

PAGE = """<!doctype html>
<html><body>
<button id="load-orders" onclick="load('/api/orders')">Load orders</button>
<button id="load-broken" onclick="load('/api/broken')">Load broken</button>
<button id="load-flaky" onclick="loadFlaky()">Load flaky</button>
<button id="open-stream" onclick="fetch('/api/stream')">Open stream</button>
<button id="release-flaky" onclick="fetch('/api/release-flaky')">Release flaky</button>
<button id="load-moved" onclick="load('/api/moved')">Load moved</button>
<button id="release-moved" onclick="fetch('/api/release-moved')">Release moved</button>
<button id="open-mix" onclick="fetch('/api/mix/stream')">Open mix stream</button>
<button id="load-mix" onclick="fetch('/api/mix/data')">Load mix data</button>
<pre id="result"></pre>
<script>
  async function load(url) {
    const response = await fetch(url);
    document.getElementById('result').textContent = await response.text();
  }
  async function loadFlaky() {
    let response = await fetch('/api/flaky');
    if (!response.ok) response = await fetch('/api/flaky');
    document.getElementById('result').textContent = await response.text();
  }
</script>
</body></html>
"""

ORDERS = '{"orders": [{"id": "Order #1042"}]}'


STREAMS_OPEN = threading.Event()
RETRY_RELEASED = threading.Event()
MOVE_RELEASED = threading.Event()


class Handler(http.server.BaseHTTPRequestHandler):
    flaky_calls = 0
    flaky_lock = threading.Lock()

    def do_GET(self):
        if self.path == "/":
            self._send(200, "text/html", PAGE)
        elif self.path == "/api/orders":
            self._send(200, "application/json", ORDERS)
        elif self.path == "/api/broken":
            self._send(500, "text/plain", "database offline")
        elif self.path == "/api/flaky":
            self._flaky()
        elif self.path in ("/api/stream", "/api/mix/stream"):
            self._stream()
        elif self.path == "/api/mix/data":
            self._send(200, "application/json", ORDERS)
        elif self.path == "/api/release-flaky":
            RETRY_RELEASED.set()
            self._send(200, "text/plain", "released")
        elif self.path == "/api/moved":
            self.send_response(302)
            self.send_header("Location", "/api/moved/final")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self.path == "/api/moved/final":
            MOVE_RELEASED.wait(30)
            self._send(200, "application/json", ORDERS)
        elif self.path == "/api/release-moved":
            MOVE_RELEASED.set()
            self._send(200, "text/plain", "released")
        else:
            self._send(404, "text/plain", "not found")

    def _flaky(self):
        # The first call fails at once. The retry is held until the suite releases it, so the failure is the
        # latest response for as long as the suite needs to observe it.
        with Handler.flaky_lock:
            Handler.flaky_calls += 1
            first = Handler.flaky_calls == 1
        if first:
            self._send(503, "text/plain", "busy")
        else:
            RETRY_RELEASED.wait(30)
            self._send(200, "application/json", ORDERS)

    def _stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(b"data: tick\n\n")
        self.wfile.flush()
        STREAMS_OPEN.wait(30)

    def _send(self, status, content_type, body):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        pass

    @classmethod
    def reset_flaky(cls):
        cls.flaky_calls = 0
        RETRY_RELEASED.clear()
        MOVE_RELEASED.clear()


@contextlib.contextmanager
def serve():
    # A server of an earlier test module set these on its way out.
    STREAMS_OPEN.clear()
    Handler.reset_flaky()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/"
    finally:
        STREAMS_OPEN.set()
        RETRY_RELEASED.set()
        MOVE_RELEASED.set()
        server.shutdown()
        server.server_close()


ELEMENT_IDS = {
    "load_orders": "#load-orders",
    "load_broken": "#load-broken",
    "load_flaky": "#load-flaky",
    "release_flaky": "#release-flaky",
    "load_moved": "#load-moved",
    "release_moved": "#release-moved",
    "open_stream": "#open-stream",
    "open_mix": "#open-mix",
    "load_mix": "#load-mix",
}


def elements_csv(locator_prefix=""):
    rows = "".join(f"{name},{locator_prefix}{locator}\n" for name, locator in ELEMENT_IDS.items())
    return "Element_Name,Element_ID\n" + rows


def _journey(name, steps, passes):
    return pytest.param(steps, passes, id=name)


def _asserts(pattern, button, assertion):
    return [f"Capture Network Responses,{pattern}", f"Press Element,${{{button}}}", assertion]


# Each journey is a suite's steps after the site opens, and whether the run passes. A failing check names a
# short timeout, since the keyword waits for a matching response until it runs out.
JOURNEYS = [
    _journey("status_and_body", _asserts("/api/orders", "load_orders", "Assert Network Response,/api/orders,200,Order #1042"), True),
    _journey("status_only", _asserts("/api/orders", "load_orders", "Assert Network Response,/api/orders,200"), True),
    _journey("body_missing", _asserts("/api/orders", "load_orders", "Assert Network Response,/api/orders,200,Order #9999,2"), False),
    _journey("wrong_status", _asserts("/api/broken", "load_broken", "Assert Network Response,/api/broken,200,database offline,2"), False),
    _journey("status_mismatch_on_success", _asserts("/api/orders", "load_orders", "Assert Network Response,/api/orders,500,Order #1042,2"), False),
    _journey("retry_that_succeeds", [
        "Capture Network Responses,/api/flaky",
        "Press Element,${load_flaky}",
        "Assert Network Response,/api/flaky,503,busy,5",
        "Press Element,${release_flaky}",
        "Assert Network Response,/api/flaky,200,Order #1042,10",
    ], True),
    _journey("stream_status_only", _asserts("/api/stream", "open_stream", "Assert Network Response,/api/stream,200"), True),
    _journey("stream_body_times_out", _asserts("/api/stream", "open_stream", "Assert Network Response,/api/stream,200,data: tick,2"), False),
    _journey("newer_response_replaces_pending_stream", [
        "Capture Network Responses,/api/mix",
        "Press Element,${open_mix}",
        "Assert Network Response,/api/mix,200",
        "Press Element,${load_mix}",
        "Assert Network Response,/api/mix,200,Order #1042,10",
    ], True),
    _journey("restarted_capture_drops_earlier_response", [
        "Capture Network Responses,/api/orders",
        "Press Element,${load_orders}",
        "Assert Network Response,/api/orders,200,Order #1042,10",
        "Capture Network Responses,/api/orders",
        "Assert Network Response,/api/orders,200,Order #1042,2",
    ], False),
]
