"""玩偶姐姐 / 麻豆系成人视频源（hongkongdollvideo.com）。

- 列表/搜索：静态解析 video-item 卡片（标题/缩略图/链接）
- 播放地址：页面内嵌 __PAGE__PARAMS__（XOR）+ embed token（MD5 派生 key XOR），
  纯 Python 解出 m3u8 地址，无需浏览器。

参考 TVSpider 的 doll.js 思路；Vercel 上已移除浏览器依赖。
"""

import hashlib
import json
import os
import re
import threading

import requests

from trans_svc import to_zh

BASE = os.path.dirname(os.path.abspath(__file__))
SITE = "https://hongkongdollvideo.com"
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"



def _proxy():
    """出站代理。成人源优先 ADULT_PROXY（Vercel Environment Variables 或「设置」面板），回落 PROXY。"""
    from env_utils import adult_proxy as _env_adult

    return _env_adult()


def _fetch(url, timeout=20):
    """抓页面（不带 Referer），手动跟随跳转。

    源站对 `/search/<关键词>`（缺尾斜杠）会回 301，而 Location 被站方配置写成了
    `https://host:65037/...` —— 客户端照着连那个端口只会超时，然后报一串看不懂的
    连接池错误。这里先按标准端口纠正 Location 再跳；端口/主机不正常的直接拒绝。
    """
    proxies = {"http": _proxy(), "https": _proxy()} if _proxy() else None
    headers = {"User-Agent": _UA}
    from urllib.parse import urljoin, urlparse, urlunparse

    # Vercel 无本机代理但配了 ADULT_RELAY 时优先走中转；中转端会跟随最多 5 次跳转，
    # 但源站 301 的坏端口已在 relay/页面 URL 侧尽量规避，这里仍只做普通 GET。
    relay_r = None
    if not proxies:
        try:
            from env_utils import env

            if env("ADULT_RELAY"):
                from main_engine import _relay_fetch

                relay_r = _relay_fetch(url, timeout=timeout, headers=headers, retries=2)
        except Exception:
            relay_r = None
    if relay_r is not None:
        return relay_r

    cur = url
    for _ in range(6):
        r = None
        last_err = None
        for _try in range(2):
            try:
                r = requests.get(
                    cur,
                    headers=headers,
                    timeout=timeout,
                    proxies=proxies,
                    allow_redirects=False,
                )
                break
            except Exception as e:
                last_err = e
        if r is None:
            raise last_err
        if r.status_code not in (301, 302, 303, 307, 308):
            break
        loc = (r.headers.get("Location") or "").strip()
        if not loc:
            break
        nxt = urljoin(cur, loc)
        p = urlparse(nxt)
        if p.scheme not in ("http", "https") or not p.hostname:
            raise ValueError("源站返回了异常跳转 %s（疑似反爬陷阱），已拒绝跟随后继续" % nxt)
        if p.port and p.port not in (80, 443):
            nxt = urlunparse(p._replace(netloc=p.hostname))
        cur = nxt
    r.raise_for_status()
    return r


def _t2s(text):
    """繁体转简体（复用 opencc，若不可用原样返回）"""
    try:
        from opencc import OpenCC
        return OpenCC("t2s").convert(text or "")
    except Exception:
        return text or ""


def search_doll(keyword, count):
    """搜索玩偶姐姐视频（默认展示最新）"""
    items = []
    if keyword:
        # 带尾斜杠：缺斜杠时源站回 301，且 Location 会被写成带 :65037 的坏地址
        url = SITE + "/search/" + _sanitize_kw(keyword) + "/"
    else:
        url = SITE
    try:
        r = _fetch(url)
    except Exception as e:
        raise ValueError(f"玩偶姐姐访问失败: {e}") from e
    seen = set()
    for m in re.finditer(
        r'<div class="video-item">\s*<div class="thumb">\s*<a[^>]+title="([^"]*)"[^>]+href="([^"]+)"[^>]*>\s*<img[^>]+src="([^"]+)"',
        r.text,
    ):
        title, href, img = m.group(1), m.group(2), m.group(3)
        if href in seen:
            continue
        seen.add(href)
        full_url = href if href.startswith("http") else SITE + href
        items.append({
            "title": _t2s(title)[:200],
            "url": full_url,
            "thumb": img,
            "source": "doll",
        })
        if len(items) >= count:
            break
    if not items:
        raise ValueError("玩偶姐姐没有搜索到结果")
    # 翻译标题为中文（已是中文则跳过）
    for it in items:
        try:
            zh = to_zh(it["title"])
            if zh and zh != it["title"]:
                it["title"] = zh[:200]
        except Exception:
            pass
    return items


def _sanitize_kw(kw):
    from urllib.parse import quote
    kw = (kw or "").strip()
    kw = re.sub(r"\s+", "+", kw)
    kw = re.sub(r"[^A-Za-z0-9\u4e00-\u9fa5+]+", "", kw)
    return quote(kw, safe="+")


def _decode_page_params(html):
    """解 hongkongdollvideo 页面内嵌 __PAGE__PARAMS__（最后 32 位为 XOR key）。"""
    m = re.search(r'var __PAGE__PARAMS__\s*=\s*"([^"]+)"', html or "")
    if not m:
        raise ValueError("未找到 __PAGE__PARAMS__")
    s = m.group(1)
    key = s[-32:]
    enc = s[:-32]
    raw = bytes(int(enc[i : i + 2], 16) ^ ord(key[(i // 2) % len(key)]) for i in range(0, len(enc), 2))
    return json.loads(raw.decode("utf-8", "replace"))


def _decode_embed_token(token):
    """解 embed 页 token（前 10 位时间戳派生 MD5 key + XOR）。"""
    ts = token[-10:]
    enc = token[:-10]
    md5 = hashlib.md5(ts.encode()).hexdigest()
    key = md5[8:24][::-1]
    out = []
    for i in range(0, len(enc), 2):
        b = int(enc[i : i + 2], 16)
        out.append(chr(b ^ ord(key[(i // 2) % len(key)])))
    return json.loads("".join(out))


def resolve_doll(url):
    """视频页 → m3u8 直链。解析流程：
    1. 取页面 HTML，解 __PAGE__PARAMS__ 得 embedUrl（带 token）；
    2. 解 token 得 stream 地址（m3u8/mp4）与标题/poster；
    3. 返回与 video_svc.resolve_video 相同的候选结构（字段在调用处补全）。
    """
    r = _fetch(url)
    if getattr(r, "status_code", 0) != 200:
        raise ValueError("玩偶姐姐页面访问失败(HTTP %s)" % getattr(r, "status_code", "?"))
    cfg = _decode_page_params(r.text)
    embed = ((cfg.get("player") or {}).get("embedUrl") or "").strip()
    if "token=" not in embed:
        raise ValueError("玩偶姐姐未找到 embedUrl/token")
    token = embed.split("token=", 1)[1].strip()
    info = _decode_embed_token(token)
    stream = (info.get("stream") or "").strip()
    if not stream.startswith("http"):
        raise ValueError("玩偶姐姐未解析到播放地址")
    title = info.get("title") or ""
    try:
        from urllib.parse import unquote
        title = unquote(title)
    except Exception:
        pass
    return {
        "title": _t2s(title)[:200] if title else "",
        "stream": stream,
        "poster": info.get("poster") or "",
        "id": info.get("id") or "",
        "url": info.get("url") or url,
    }

