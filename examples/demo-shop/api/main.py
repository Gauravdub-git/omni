"""Demo API: standard library only, so it runs without installing anything."""

import json
import random
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8710


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"ok": True, "orders": random.randint(1, 99)}).encode()
        self.send_response(200 if self.path in ("/health", "/orders") else 404)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, message, *args):
        print(f"\x1b[36mapi\x1b[0m {message % args}")


if __name__ == "__main__":
    print("Loading the catalogue…")
    time.sleep(1.5)
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"\x1b[32mListening\x1b[0m on http://127.0.0.1:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Closing the catalogue neatly")
