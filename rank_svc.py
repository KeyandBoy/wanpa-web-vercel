# -*- coding: utf-8 -*-
"""轻量本地图片搜索结果排序与 URL 去重。"""
import re
from urllib.parse import unquote, urlsplit, urlunsplit

_GENERIC = re.compile(r"(?:logo|banner|avatar|icon|sprite|placeholder|watermark|loading)", re.I)


def normalize_url(url):
    try:
        p = urlsplit((url or "").strip())
        host = (p.hostname or "").lower()
        path = re.sub(r"/+", "/", unquote(p.path or "/"))
        # 忽略常见缩略图和追踪参数，保留其他站点参数。
        query = "&".join(x for x in p.query.split("&") if x and not re.match(
            r"^(?:utm_[^=]+|w|h|width|height|size|quality|format)=", x, re.I
        ))
        return urlunsplit((p.scheme.lower(), host, path.rstrip("/"), query, ""))
    except Exception:
        return (url or "").split("#", 1)[0]


def score(keyword, item):
    words = [x.lower() for x in re.findall(r"[0-9a-z\u4e00-\u9fff]+", keyword or "") if x]
    title = (item.get("title") or "").lower()
    desc = (item.get("desc") or "").lower()
    url = (item.get("url") or "").lower()
    hay = f"{title} {desc} {url}"
    value = 0.0
    for word in words:
        if word in title:
            value += 3.0
        elif word in desc:
            value += 1.5
        elif word in url:
            value += 1.0
    if _GENERIC.search(url) or _GENERIC.search(title):
        value -= 6.0
    return round(value, 3)


def rank(keyword, items):
    best = {}
    for item in items or []:
        if not isinstance(item, dict) or not item.get("url"):
            continue
        key = normalize_url(item["url"])
        if not key:
            continue
        item = dict(item)
        item["_score"] = score(keyword, item)
        if key not in best or item["_score"] > best[key]["_score"]:
            best[key] = item
    return sorted(best.values(), key=lambda x: x["_score"], reverse=True)
