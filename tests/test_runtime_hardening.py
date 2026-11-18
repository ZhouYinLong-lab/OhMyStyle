from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from provider_runtime import call_http_json_provider  # noqa: E402
from session_store import SQLiteSessionStore  # noqa: E402


class _RetryHandler(BaseHTTPRequestHandler):
    attempts = 0

    def do_POST(self) -> None:  # noqa: N802
        type(self).attempts += 1
        if type(self).attempts == 1:
            self.send_response(503)
            self.end_headers()
            self.wfile.write(b"temporary")
            return
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length))
        body = json.dumps({"received": payload["session_id"], "request_id": self.headers["X-Request-ID"]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        return


class RuntimeHardeningTests(unittest.TestCase):
    def test_sqlite_session_store_round_trip_is_detached(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteSessionStore(Path(directory) / "sessions.db")
            original = {"session_id": "oms-test", "phase": "ready", "events": []}
            store.put(original)
            loaded = store.get("oms-test")
            loaded["phase"] = "generated"
            self.assertEqual(store.get("oms-test")["phase"], "ready")
            store.close()

    def test_http_provider_retries_transient_failure_and_emits_metadata(self) -> None:
        _RetryHandler.attempts = 0
        server = ThreadingHTTPServer(("127.0.0.1", 0), _RetryHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = call_http_json_provider(
                {"session_id": "oms-test", "prompt": "test"},
                {"url": f"http://127.0.0.1:{server.server_port}", "retry_backoff": 0},
            )
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["provider_meta"]["attempts"], 2)
            self.assertEqual(result["response"]["received"], "oms-test")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
