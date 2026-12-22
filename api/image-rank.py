import json
from http.server import BaseHTTPRequestHandler

from rank_svc import rank


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            length = min(int(self.headers.get("Content-Length", "0") or 0), 1_000_000)
            data = json.loads(self.rfile.read(length) or b"{}")
            items = rank(str(data.get("keyword") or ""), data.get("items") or [])
            body = json.dumps({"items": items}, ensure_ascii=False).encode("utf-8")
            status = 200
        except Exception as e:
            body = json.dumps({"error": str(e)}, ensure_ascii=False).encode("utf-8")
            status = 400
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
