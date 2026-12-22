import json
import re
from http.server import BaseHTTPRequestHandler

from _ds_core import available, chat
from rank_svc import score

_SYSTEM = (
    "你是图片搜索结果筛选助手。只按候选标题、描述和网址文字判断其与关键词是否相关。"
    "只输出保留的编号，每行一个；不要解释。"
)


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            length = min(int(self.headers.get("Content-Length", "0") or 0), 500_000)
            data = json.loads(self.rfile.read(length) or b"{}")
            keyword = str(data.get("keyword") or "")[:120]
            items = [x for x in (data.get("items") or [])[:80] if isinstance(x, dict)]
            level = data.get("strictness")
            floor = {"loose": -2, "standard": -1, "strict": 0}.get(level, -1)
            if not available():
                kept = items
                candidates = []
            else:
                kept = []
                candidates = [x for x in items if score(keyword, x) > floor]
            sent = 0
            if candidates:
                lines = []
                for i, item in enumerate(candidates):
                    text = " | ".join(str(item.get(k) or "")[:100] for k in ("title", "desc", "url"))
                    lines.append(f"{i + 1}\t{text}")
                prompt = (
                    f"关键词：{keyword}\n候选（编号、标题/描述/网址）：\n"
                    + "\n".join(lines)
                    + "\n保留真正相关的图片候选编号。"
                )
                try:
                    answer = chat(_SYSTEM, prompt, max_tokens=min(500, len(candidates) * 5 + 40), temperature=0.1)
                    ids = {int(x) for x in re.findall(r"\d+", answer) if 0 < int(x) <= len(candidates)}
                    kept.extend(item for i, item in enumerate(candidates, 1) if i in ids)
                    sent = len(candidates)
                except Exception:
                    # 未配置密钥或上游异常时安全降级为全保留。
                    kept = items
            body = json.dumps({
                "items": kept,
                "stats": {"sent": sent, "kept": len(kept), "dropped": len(items) - len(kept)},
            }, ensure_ascii=False).encode("utf-8")
            status = 200
        except Exception as e:
            body = json.dumps({"error": str(e)}, ensure_ascii=False).encode("utf-8")
            status = 400
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
