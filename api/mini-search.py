import json
import os
import sys
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mini_search_core import search_images


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        qs = parse_qs(urlparse(self.path).query)
        keyword = (qs.get("keyword") or [""])[0]
        authorization = (self.headers.get("Authorization") or "").strip()
        token = (
            authorization[7:].strip()
            if authorization.lower().startswith("bearer ")
            else (qs.get("token") or [""])[0]
        )
        if len(keyword) > 300:
            body = json.dumps({"error": "keyword 最多 300 个字符"}, ensure_ascii=False).encode("utf-8")
            self.send_response(400)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        try:
            result = search_images(keyword, token=token)
            status = 200
            payload = result
        except ValueError as exc:
            status = 400
            payload = {"error": str(exc), "error_type": "invalid_request"}
        except Exception as exc:
            status = 500
            payload = {"error": str(exc), "error_type": "search_error"}
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
