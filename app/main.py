
"""Standard-library web server for the WorkPilot demo."""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from app.api.requests import prepare_repair_proposal

WEB_PAGE = Path(__file__).resolve().parent / "web" / "index.html"


class WorkPilotHandler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path not in ("/", "/index.html"):
            self._send(404, b"Not found", "text/plain; charset=utf-8")
            return

        self._send(
            200,
            WEB_PAGE.read_bytes(),
            "text/html; charset=utf-8",
        )

    def do_POST(self) -> None:
        if urlsplit(self.path).path != "/api/repair-requests":
            self._send(404, b"Not found", "text/plain; charset=utf-8")
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length))
            proposal = prepare_repair_proposal(payload)
            body = json.dumps(proposal).encode("utf-8")
            self._send(200, body, "application/json; charset=utf-8")

        except (json.JSONDecodeError, ValueError) as exc:
            body = json.dumps({"error": str(exc)}).encode("utf-8")
            self._send(400, body, "application/json; charset=utf-8")

    def log_message(self, format: str, *args) -> None:
        print("[workpilot] " + format % args)


def main() -> None:
    host = "0.0.0.0"
    port = int(os.environ.get("PORT", "8000"))

    server = ThreadingHTTPServer((host, port), WorkPilotHandler)

    print(f"WorkPilot demo running on {host}:{port}")
    print("Simulated catalogue and availability only; no bookings are made.")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopping WorkPilot server.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
