"""Read-only, synthetic boarding desk for the connector demo. No real flights."""
import hashlib
import hmac
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def serve(board, verifier, port=8080):
    if len(verifier) != 32 or not any(verifier):
        raise ValueError("Expected a SHA-256 verifier")
    pages = {f"/updates/{i}": json.dumps(row).encode() for i, row in enumerate(board)}

    class Board(BaseHTTPRequestHandler):
        server_version = "Board"
        sys_version = ""

        def log_message(self, *args):
            pass

        def do_GET(self):
            scheme, _, candidate = self.headers.get("Authorization", "").partition(" ")
            digest = hashlib.sha256(candidate.encode()).digest()
            if scheme != "Bearer" or not candidate or not hmac.compare_digest(digest, verifier):
                status, body = 401, b"{}"
            elif self.path not in pages:
                status, body = 404, b"{}"
            else:
                status, body = 200, pages[self.path]
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return ThreadingHTTPServer(("0.0.0.0", port), Board)


if __name__ == "__main__":
    data = json.loads(Path(__file__).with_name("board.json").read_text())
    check = bytes.fromhex(Path(".board-verifier").read_text().strip())
    with serve(data, check) as server:
        server.serve_forever()
