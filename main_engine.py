import argparse
import hashlib
import html
import json
import os
import random
import re
import sys
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from io import BytesIO
from urllib.parse import quote, urljoin

import requests
from bs4 import BeautifulSoup
from PIL import Image

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

WATERMARK_MARKS = ("watermark", "shuiyin", "logo", "mark", "sign")
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")

# 成人源域名（图片搜索/图床下载）：这些域名优先走 ADULT_PROXY，未配回落 PROXY。
_ADULT_HOST_SUFFIXES = (
    "pornhub.com", "phncdn.com", "pornpics.com", "newpornpics.com", "cdni.newpornpics.com",
    "photos18.com", "knit.bid", "foamgirl.net",
    "xiurenai.com", "afxfl.com", "meitulu.me", "meirenhu.com", "ddtuku.com",
    "jjiutu.com", "mmdb.cc", "05mm3a.cc", "05mm3.cc", "mm3i.cc", "xiaohun5.com",
    "xiutuws.com",
    "xsnvshen.com", "xsnvshen.co", "anime-pictures.net", "pictoa.com", "nsfw.xxx",
    "konachan.net",
    "pixiv.net", "pximg.net", "qvujkzrd.cc", "hhe62.com", "xhamster.com",
    "wnacg.com", "wnacg.org", "177picyy.com", "ho5ho.com", "caitlin.top",
    "rokuhentai.com", "h-webtoon.com", "cartoon18.com",
    "sexacg.xyz", "hentaiclap.com", "hentairun.com", "allporncomic.com",
    "8muses.io", "ilikecomix.com",
    # 成人小说 / 视频源（走 ADULT_RELAY 中转时需命中成人域名判定）
    "thothub.vip", "thothub.to", "xnxx.com", "xvideos.com",
    "hongkongdollvideo.com", "cdn2020.com", "aaanovel.com", "1000novel.com", "hhhbook.com",
    "canovel.com", "h528.com", "bdsmcafe.com", "chyoa.com",
    "alicesw.com", "zfxdrshm.top",
)


def _is_adult_url(url):
    try:
        host = url.split("/")[2].lower().split(":")[0]
    except (IndexError, ValueError):
        return False
    return any(host == s or host.endswith("." + s) for s in _ADULT_HOST_SUFFIXES)


def _pick_proxies(url, session=None):
    """成人域名走 ADULT_PROXY；其余仅在没有显式 session 时吃全局 PROXY。"""
    try:
        if _is_adult_url(url):
            from env_utils import adult_proxies as _pick

            return _pick()
        if session is not None:
            return None
        from env_utils import proxies as _pick

        return _pick()
    except Exception:
        return None


def _relay_eligible(url):
    """成人域名且配置了 ADULT_RELAY（本机中转取回）时可走兜底。"""
    if not _is_adult_url(url):
        return False
    try:
        from env_utils import env

        return bool(env("ADULT_RELAY"))
    except Exception:
        return False


def _relay_fetch(url, params=None, timeout=30, headers=None, retries=2):
    """经 ADULT_RELAY 中转取回（Vercel 出口被源站封时的兜底路径）。"""
    from env_utils import env

    base = (env("ADULT_RELAY") or "").rstrip("/")
    if not base:
        raise RuntimeError("ADULT_RELAY 未配置")
    full = requests.Request("GET", url, params=params).prepare().url
    last = None
    for i in range(max(retries, 1)):
        try:
            r = requests.get(
                base + "/fetch?u=" + quote(full, safe=""),
                headers=headers or HEADERS,
                timeout=max(timeout, 30),
            )
            furl = r.headers.get("X-Final-Url")
            if furl:
                r.url = furl
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            last = e
            time.sleep(1.5 * (i + 1))
    raise last


def http_get(url, params=None, timeout=20, retries=3, session=None, verify=True, headers=None):
    last = None
    proxies = _pick_proxies(url, session)
    relay_ok = _relay_eligible(url)
    # Vercel 无本机代理但配置了 ADULT_RELAY：成人源优先走中转，避免直连被源站
    # 降级成 200 空壳页（如 Pornhub 相册）时错误地当成“无结果”。
    if relay_ok and not proxies and session is None:
        try:
            return _relay_fetch(url, params=params, timeout=timeout, headers=headers)
        except Exception as e:
            last = e
    for i in range(retries):
        try:
            client = session if session is not None else requests
            r = client.get(
                url,
                headers=headers or HEADERS,
                params=params,
                timeout=timeout,
                verify=verify,
                proxies=proxies,
            )
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            last = e
            code = getattr(getattr(e, "response", None), "status_code", None)
            if code == 429:
                time.sleep(5 * (i + 1))
            elif relay_ok:
                pass  # 成人源直连失败无意义，立即尝试下一次/中转兜底
            else:
                time.sleep(1.5 * (i + 1))
    if relay_ok:
        try:
            return _relay_fetch(url, params=params, timeout=timeout, headers=headers)
        except Exception as e:
            last = e
    raise last


def http_get_browser(url, params=None, timeout=20, retries=2, session=None, headers=None):
    """反爬较严的图站 (pexels/pixabay/unsplash 等): 普通请求被拦时换 curl_cffi 仿浏览器指纹重试"""
    last = None
    for i in range(max(retries, 1)):
        try:
            return http_get(url, params=params, timeout=timeout, retries=1, session=session, headers=headers)
        except Exception as e:
            last = e
        try:
            from curl_cffi import requests as creq

            proxies = _pick_proxies(url, session)
            r = creq.get(
                url,
                params=params,
                headers={**HEADERS, **(headers or {})},
                timeout=timeout,
                proxies=proxies,
                impersonate="chrome131",
            )
            if r.status_code == 200:
                return r
            not_cfg = (
                "（未配置 ADULT_PROXY/PROXY）"
                if _is_adult_url(url)
                else "（未配置 PROXY）"
            )
            last = ValueError(
                f"HTTP {r.status_code} 反爬拦截"
                f"{'（出口已走代理仍被拦）' if proxies else not_cfg}"
            )
        except Exception as e:
            last = e
        time.sleep(1)
    raise last


def _en_keyword(keyword):
    """站内页被拦时的 Bing 兜底要英文查询才有结果，先尝试翻译"""
    try:
        from trans_svc import has_chinese, to_en

        if has_chinese(keyword):
            return to_en(keyword) or keyword
    except Exception:
        pass
    return keyword


def _serp_stock(query, hosts, pattern=None, per_page=20):
    """图站站内页被反爬拦截时，改用 Bing 图片搜索其 CDN 前缀兜底拿原图直链"""
    if isinstance(hosts, str):
        hosts = (hosts,)
    variants = [query]
    parts = [p for p in query.split(" ") if p]
    if len(parts) > 1:
        variants.append(" ".join(parts[1:] + parts[:1]))
    for q in dict.fromkeys(variants):
        items = _serp_stock_once(q, hosts, pattern, per_page)
        if items:
            return items
    return []


def _serp_stock_once(query, hosts, pattern=None, per_page=20):
    items, seen = [], set()
    session = None
    extra = {"mkt": "en-US", "setlang": "en", "cc": "US"}
    for page in range(2):
        hits = []
        for attempt in range(3):
            try:
                if session is None:
                    session = _bing_session()
                hits = search_bing_page(query, page, per_page=35, session=session, extra=extra)
            except Exception:
                hits = []
            if hits:
                break
            session = None
            time.sleep(2 + attempt * 2)
        if not hits:
            break
        for it in hits:
            u = (it.get("url") or "").split("?")[0]
            if not any(h in u for h in hosts):
                continue
            if pattern and not re.search(pattern, u):
                continue
            if u in seen:
                continue
            seen.add(u)
            items.append(
                {
                    "url": u,
                    "title": it.get("title") or "",
                    "width": it.get("width"),
                    "height": it.get("height"),
                }
            )
            if len(items) >= per_page:
                return items
        if len(items) >= 5:
            break
    return items


def search_bing_page(keyword, page, per_page=35, session=None, extra=None):
    params = {"q": keyword, "first": page * per_page, "count": per_page}
    if extra:
        params.update(extra)
    r = http_get(
        "https://www.bing.com/images/search",
        params=params,
        session=session,
    )
    soup = BeautifulSoup(r.text, "html.parser")
    items = []
    for a in soup.select("a.iusc"):
        m = a.get("m")
        if not m:
            continue
        try:
            data = json.loads(m)
        except (json.JSONDecodeError, ValueError):
            continue
        img = data.get("murl") or data.get("purl")
        if img:
            items.append(
                {
                    "url": img,
                    "thumb": data.get("turl") or "",
                    # Bing 的真实标题通常在 m JSON 的 t 中，<a t> 经常为空。
                    "title": data.get("t") or a.get("t", "") or keyword,
                    "desc": data.get("desc") or "",
                    "sourceUrl": data.get("purl") or "",
                    "width": data.get("mw"),
                    "height": data.get("mh"),
                }
            )
    return items


def _bing_session():
    try:
        from curl_cffi import requests as cr

        s = cr.Session(impersonate="chrome")
    except Exception:
        s = requests.Session()
    try:
        s.get("https://www.bing.com", timeout=20)
    except Exception:
        pass
    return s


def search_bing(keyword, count, delay):
    session = _bing_session()
    results = []
    page = 0
    while len(results) < count:
        found = search_bing_page(keyword, page, session=session)
        if not found:
            break
        results.extend(found)
        page += 1
        time.sleep(delay * random.uniform(0.5, 1.5))
    try:
        session.close()
    except Exception:
        pass
    return results[:count]


def search_baidu_page(keyword, page, per_page=30):
    r = http_get(
        "https://image.baidu.com/search/acjson",
        params={
            "tn": "resultjson_com",
            "ipn": "rj",
            "word": keyword,
            "pn": page * per_page,
            "rn": per_page,
        },
    )
    data = r.json()
    items = []
    for item in data.get("data") or []:
        if not item:
            continue
        img = None
        for key in ("middleURL", "thumbURL", "objURL"):
            url = item.get(key)
            if url and url.startswith(("http://", "https://")):
                img = url
                break
        if not img:
            for rep in item.get("replaceUrl") or []:
                if (rep.get("ObjUrl") or "").startswith(("http://", "https://")):
                    img = rep["ObjUrl"]
                    break
        if not img:
            continue
        items.append(
            {
                "url": img,
                "title": item.get("fromPageTitle") or keyword,
                "width": item.get("width"),
                "height": item.get("height"),
            }
        )
    return items


def search_baidu(keyword, count, delay):
    results = []
    page = 0
    while len(results) < count:
        found = search_baidu_page(keyword, page)
        if not found:
            break
        results.extend(found)
        page += 1
        time.sleep(delay * random.uniform(0.8, 1.6))
    return results[:count]


_pixabay_session = None


def _get_pixabay_session():
    global _pixabay_session
    if _pixabay_session is None:
        session = requests.Session()
        session.headers.update(HEADERS)
        session.headers.update(
            {
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Referer": "https://pixabay.com/",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Dest": "document",
            }
        )
        try:
            session.get("https://pixabay.com/", timeout=20)
        except requests.RequestException:
            pass
        _pixabay_session = session
    return _pixabay_session


def pixabay_page(keyword, page, api_key, per_page=200):
    if api_key:
        r = http_get(
            "https://pixabay.com/api/",
            params={
                "key": api_key,
                "q": keyword,
                "per_page": per_page,
                "page": page,
                "image_type": "photo",
            },
        )
        hits = r.json().get("hits") or []
        items = []
        for h in hits:
            url = h.get("largeImageURL") or h.get("webformatURL")
            if url:
                items.append(
                    {
                        "url": url,
                        "title": h.get("tags") or keyword,
                        "width": h.get("imageWidth"),
                        "height": h.get("imageHeight"),
                        "page": h.get("pageURL"),
                    }
                )
        return items, len(hits) >= per_page

    session = _get_pixabay_session()
    base_url = f"https://pixabay.com/images/search/{quote(keyword)}/"
    url = base_url if page == 1 else f"{base_url}?pagi={page}"
    try:
        r = http_get_browser(url, timeout=20, retries=2, session=session)
    except Exception as e:
        raise ValueError(f"Pixabay 反爬拦截: {e}（可配置 PIXABAY_KEY 走官方 API）") from e
    by_id = {}
    raw_urls = set(re.findall(r"https://cdn\.pixabay\.com/photo/[^\s\"']+", r.text))
    for u in raw_urls:
        u = u.split("?")[0]
        m = re.search(r"(.*)_(\d+)(?:_(\d+))?\.(jpg|png)$", u)
        if not m:
            continue
        base, w = m.group(1), int(m.group(2))
        h = int(m.group(3)) if m.group(3) else None
        cur = by_id.get(base)
        if cur is None or w > cur["width"]:
            by_id[base] = {"url": u, "width": w, "height": h}
    items = [
        {"url": v["url"], "title": keyword, "width": v["width"], "height": v["height"]}
        for v in by_id.values()
    ]
    return items, page == 1 and bool(items)


def search_pixabay(keyword, count, api_key, delay):
    results = []
    page = 1
    while len(results) < count:
        items, has_more = pixabay_page(keyword, page, api_key)
        if not items:
            break
        results.extend(items)
        if not has_more:
            break
        page += 1
        time.sleep(delay * random.uniform(0.8, 1.6))
    return results[:count]


# ========== 扩展数据源 ==========

def search_sogou_page(keyword, page, per_page=48):
    """搜狗图片: pic.sogou.com/napi JSON 接口(风控严格)"""
    r = http_get(
        "https://pic.sogou.com/napi/pc/searchList",
        params={"mode": 1, "query": keyword, "start": page * per_page, "xml_len": per_page},
        retries=1,
    )
    d = r.json()
    if not (d.get("data") or {}).get("items"):
        raise ValueError("搜狗图片风控严格(forbid), 可能暂时无法使用")
    items = []
    for item in d["data"]["items"]:
        url = item.get("picUrl") or item.get("thumbUrl") or ""
        if not url.startswith(("http://", "https://")):
            continue
        items.append(
            {
                "url": url,
                "title": item.get("title") or keyword,
                "width": item.get("width"),
                "height": item.get("height"),
            }
        )
    return items


def search_so360_page(keyword, page, per_page=60):
    """360图片: image.so.com/j JSON 接口"""
    r = http_get(
        "https://image.so.com/j",
        params={"q": keyword, "pn": per_page, "sn": page * per_page},
    )
    data = r.json()
    items = []
    for item in data.get("list") or []:
        url = item.get("img") or item.get("thumb") or ""
        if not url.startswith(("http://", "https://")):
            continue
        items.append(
            {
                "url": url,
                "title": item.get("title") or keyword,
                "width": item.get("width"),
                "height": item.get("height"),
            }
        )
    return items


def search_huaban_page(keyword, page, per_page=20):
    """花瓣网: 需要登录, 失败时抛异常提示"""
    try:
        r = http_get(
            "https://api.huaban.com/search",
            params={"q": keyword, "per_page": per_page, "page": page + 1},
            retries=1,
        )
    except Exception as e:
        raise ValueError(f"花瓣网访问失败: {e}") from e
    if r.status_code in (401, 403):
        raise ValueError("花瓣网需要登录, 无法爬取")
    data = r.json()
    items = []
    for pin in (data.get("pins") or []) if isinstance(data, dict) else []:
        file = pin.get("file") or {}
        url = file.get("real_domain") or ""
        if url:
            url = "https://hbimg.huaban.com/" + url.lstrip("/")
            items.append(
                {"url": url, "title": pin.get("raw_text") or keyword, "width": None, "height": None}
            )
    return items


def search_tuchong_page(keyword, page, per_page=20):
    """图虫: 需登录态, 失败时抛异常提示"""
    try:
        r = http_get(
            "https://tuchong.com/rest-api/v2/search",
            params={"query": keyword, "type": "post", "page": page + 1, "count": per_page},
            retries=1,
        )
    except Exception as e:
        raise ValueError(f"图虫访问失败: {e}") from e
    if r.status_code in (401, 403):
        raise ValueError("图虫需要登录, 无法爬取")
    data = r.json()
    items = []
    for post in ((data.get("data") or {}).get("post_list") or []):
        for img in (post.get("images") or [])[:5]:
            url = img.get("img_id") or img.get("img_url") or ""
            if url.startswith("http"):
                items.append({"url": url, "title": post.get("post_title") or keyword, "width": None, "height": None})
    return items


def _walk_strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for v in node.values():
            yield from _walk_strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk_strings(v)


def search_google_page(keyword, page, per_page=20, verify=True):
    """Google 图片: HTML 解析 AF_initDataCallback; 反爬强, 失败返回空"""
    try:
        r = http_get(
            "https://www.google.com/search",
            params={"tbm": "isch", "q": keyword, "start": page * per_page},
            retries=1,
            verify=verify,
        )
    except Exception as e:
        raise ValueError(f"Google 访问失败(可能需要代理): {e}") from e
    if r.status_code != 200 or "AF_initDataCallback" not in r.text:
        raise ValueError("Google 返回验证页或不可用, 可能需要代理")
    text = r.text
    items = []
    seen = set()
    for m in re.finditer(r"data:function\(\)\{return (\[.*?\])\}", text):
        try:
            data = json.loads(m.group(1))
        except (json.JSONDecodeError, ValueError):
            continue
        for s in _walk_strings(data):
            if (
                isinstance(s, str)
                and s.startswith(("http://", "https://"))
                and "google" not in s
                and "gstatic" not in s
                and s not in seen
            ):
                seen.add(s)
                items.append({"url": s, "title": keyword, "width": None, "height": None})
    if not items:
        for m in re.finditer(r"https://encrypted-tbn0\.gstatic\.com/images\?q=tbn:[^\"&\\]+", text):
            u = m.group(0)
            if u not in seen:
                seen.add(u)
                items.append({"url": u, "title": keyword, "width": None, "height": None})
    return items[:per_page]


def search_yahoo_page(keyword, page, per_page=20):
    """Yahoo 图片: HTML 解析 (curl_cffi 模拟 Chrome TLS 指纹, 绕过 JA3 反爬)"""
    try:
        from curl_cffi import requests as cr

        try:
            from env_utils import proxies as _proxies

            proxies = _proxies()
        except Exception:
            proxies = None
        r = cr.get(
            "https://images.search.yahoo.com/search/images",
            params={"p": keyword, "b": page * per_page + 1},
            impersonate="chrome131",
            timeout=20,
            proxies=proxies or None,
        )
        if r.status_code != 200:
            raise ValueError(f"Yahoo 返回 {r.status_code}")
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(f"Yahoo 访问失败(可能需要代理): {e}") from e
    items = []
    seen = set()
    for m in re.finditer(r'data-src="(https?://[^"]+)"', r.text):
        u = m.group(1)
        if u in seen or not u.startswith(("http://", "https://")):
            continue
        seen.add(u)
        items.append({"url": u, "title": keyword, "width": None, "height": None})
    for m in re.finditer(r'<img[^>]+src="(https?://tse[^"]+)"', r.text):
        u = m.group(1)
        if u in seen:
            continue
        seen.add(u)
        items.append({"url": u, "title": keyword, "width": None, "height": None})
    return items[:per_page]


def search_openverse_page(keyword, page, per_page=20):
    """Openverse 聚合图库: 官方开放 JSON API (免 key)"""
    try:
        r = http_get(
            "https://api.openverse.org/v1/images/",
            params={"q": keyword, "page": page, "page_size": per_page},
            retries=1,
        )
        data = r.json()
    except Exception as e:
        raise ValueError(f"Openverse 访问失败: {e}") from e
    items = []
    for hit in data.get("results") or []:
        url = hit.get("url")
        if url:
            items.append(
                {
                    "url": url,
                    "title": hit.get("title") or keyword,
                    "width": None,
                    "height": None,
                }
            )
    return items


def search_wikimedia_page(keyword, page, per_page=20):
    """Wikimedia Commons: 官方 API (免 key), 百科大图"""
    try:
        r = http_get(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "generator": "search",
                "gsrsearch": keyword,
                "gsrlimit": per_page,
                "gsrnamespace": 6,
                "gsroffset": (page - 1) * per_page,
                "prop": "imageinfo",
                "iiprop": "url|size|mime",
                "iiurlwidth": 1600,
                "format": "json",
            },
            retries=1,
        )
        data = r.json()
    except Exception as e:
        raise ValueError(f"Wikimedia 访问失败: {e}") from e
    items = []
    for p in (data.get("query", {}).get("pages") or {}).values():
        ii = (p.get("imageinfo") or [{}])[0]
        url = ii.get("thumburl") or ii.get("url") or ""
        if "wikimedia.org" in url:
            url = url.split("?")[0]
        mime = ii.get("mime") or ""
        if url and mime.startswith("image/") and mime not in ("image/svg+xml", "image/tiff"):
            items.append(
                {
                    "url": url,
                    "title": (p.get("title") or "").replace("File:", "") or keyword,
                    "width": ii.get("width"),
                    "height": ii.get("height"),
                }
            )
    return items


def search_wallhaven_page(keyword, page, per_page=20):
    """Wallhaven 壁纸: 官方 JSON API (免 key)"""
    try:
        r = http_get(
            "https://wallhaven.cc/api/v1/search",
            params={"q": keyword, "page": page, "atleast": "1920x1080"},
            retries=1,
        )
        data = r.json()
    except Exception as e:
        raise ValueError(f"Wallhaven 访问失败: {e}") from e
    items = []
    for hit in data.get("data") or []:
        url = hit.get("path")
        if url:
            items.append(
                {
                    "url": url,
                    "title": keyword,
                    "width": hit.get("dimension_x"),
                    "height": hit.get("dimension_y"),
                }
            )
    return items


def search_pxhere_page(keyword, page, per_page=20):
    """pxhere: CC0 摄影图库 HTML"""
    try:
        r = http_get(
            "https://pxhere.com/zh/search",
            params={"q": keyword, "page": page},
            retries=3,
        )
        urls = re.findall(r'src="(https://c\.pxhere\.com/photos/[^"]+)"', r.text)
    except Exception as e:
        raise ValueError(f"pxhere 访问失败: {e}") from e
    items, seen = [], set()
    for u in urls:
        u = u.split("!")[0]
        if u in seen:
            continue
        seen.add(u)
        items.append({"url": u, "title": keyword, "width": None, "height": None})
    return items[:per_page]


def search_duitang_page(keyword, page, per_page=20):
    """堆糖: 中文美图, 公开 JSON 接口 (免 key)"""
    try:
        r = http_get(
            "https://www.duitang.com/napi/blog/list/by_search/",
            params={"kw": keyword, "start": (page - 1) * 24, "limit": 24},
            retries=1,
        )
        data = r.json()
    except Exception as e:
        raise ValueError(f"堆糖访问失败: {e}") from e
    items = []
    for it in data.get("data", {}).get("object_list") or []:
        photo = it.get("photo") or {}
        url = photo.get("path")
        if url:
            items.append(
                {
                    "url": url,
                    "title": keyword,
                    "width": photo.get("width"),
                    "height": photo.get("height"),
                }
            )
    return items


def search_pexels_page(keyword, page, per_page=20, api_key=""):
    """Pexels: 免版权摄影图库 (优先 API，无 key 时 HTML 爬取)"""
    if api_key:
        try:
            r = http_get(
                "https://api.pexels.com/v1/search",
                params={"query": keyword, "page": page, "per_page": per_page},
                headers={**HEADERS, "Authorization": api_key},
                retries=2,
            )
            data = r.json()
            items = []
            for photo in data.get("photos") or []:
                url = photo.get("src") and photo["src"].get("large2x") or photo.get("src", {}).get("large", "")
                if url:
                    items.append({
                        "url": url,
                        "title": photo.get("alt") or keyword,
                        "width": photo.get("width"),
                        "height": photo.get("height"),
                    })
            return items
        except Exception as e:
            raise ValueError(f"Pexels API 访问失败: {e}") from e
    last = None
    urls = []
    try:
        r = http_get_browser(
            "https://www.pexels.com/search/" + quote(keyword) + "/",
            params={"page": page},
            retries=2,
        )
        urls = re.findall(
            r"https://images\.pexels\.com/photos/\d+/pexels-photo-\d+\.jpeg", r.text
        )
        if not urls:
            raise ValueError("站内页未解析到图片")
    except Exception as e:
        last = e
    if not urls:
        items = _serp_stock(
            f"images.pexels.com {_en_keyword(keyword)}",
            "images.pexels.com",
            r"/photos/\d+/pexels-photo-\d+\.jpe?g$",
        )
        if items:
            return items
        raise ValueError(
            f"Pexels 站内页被拦截且 Bing 兜底无结果: {last}（可配置 PEXELS_KEY 走官方 API）"
        ) from last
    items, seen = [], set()
    items, seen = [], set()
    for u in urls:
        if u in seen:
            continue
        seen.add(u)
        items.append({"url": u, "title": keyword, "width": None, "height": None})
    return items[:per_page]


def search_giphy_page(keyword, page, per_page=20):
    """Giphy: 动图库 HTML (原图 gif)"""
    try:
        r = http_get(
            "https://giphy.com/search/" + quote(keyword),
            retries=1,
        )
        urls = re.findall(r"https://media\d+\.giphy\.com/media/[^\"']+/giphy\.gif", r.text)
    except Exception as e:
        raise ValueError(f"Giphy 访问失败: {e}") from e
    items, seen = [], set()
    for u in urls:
        # 聊天内嵌动图使用 Giphy 的 200w 轻量版本，加载和识图都更快；保留 gif 格式。
        u = re.sub(r"/giphy\.gif$", "/200w.gif", u)
        if u in seen:
            continue
        seen.add(u)
        items.append({"url": u, "title": keyword, "width": None, "height": None})
    return items[:per_page]


def search_wallhere_page(keyword, page, per_page=20):
    """Wallhere 壁纸: HTML (免 key, 标签页可直连)"""
    try:
        r = http_get(
            "https://wallhere.com/zh/search",
            params={"q": keyword, "page": page},
            retries=1,
        )
        # 原图 /photos/... 实测被图床 403(IP 级)，同域 /images/...!s1/!s2 缩略图可用，取更大的 s2
        urls = re.findall(r"https://c\.wallhere\.com/images/[^\"'\s]+\.jpg(?:!\w+)?", r.text)
    except Exception as e:
        raise ValueError(f"Wallhere 访问失败(可能需要代理): {e}") from e
    items, seen = [], set()
    for u in urls:
        base = u.split("!")[0]
        if base in seen:
            continue
        seen.add(base)
        items.append({"url": base + "!s2", "title": keyword, "width": None, "height": None})
    return items[:per_page]


def search_yande_page(keyword, page, per_page=20):
    """yande.re: 动漫壁纸站公开 JSON API (需代理)"""
    try:
        r = http_get(
            "https://yande.re/post.json",
            params={"tags": keyword, "limit": per_page, "page": page},
            retries=1,
        )
        data = r.json()
    except Exception as e:
        raise ValueError(f"yande.re 访问失败(可能需要代理): {e}") from e
    items = []
    for hit in data if isinstance(data, list) else []:
        url = hit.get("sample_url") or hit.get("file_url")
        if url:
            items.append(
                {
                    "url": url,
                    "title": keyword,
                    "width": hit.get("sample_width") or hit.get("width"),
                    "height": hit.get("sample_height") or hit.get("height"),
                }
            )
    return items


def search_youtube_page(keyword, page, per_page=20):
    """YouTube 缩略图: 解析 ytInitialData 取视频封面"""
    try:
        r = http_get(
            "https://www.youtube.com/results",
            params={"search_query": keyword, "page": page},
            retries=1,
        )
    except Exception as e:
        raise ValueError(f"YouTube 访问失败(可能需要代理): {e}") from e
    if "ytInitialData" not in r.text:
        raise ValueError("YouTube 页面结构异常(可能需要代理)")
    m = re.search(r"var ytInitialData = (\{.*?\});", r.text, re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(1))
    except json.JSONDecodeError:
        return []
    items = []
    seen = set()
    video_ids = set()

    def walk(node):
        if isinstance(node, dict):
            vr = node.get("videoRenderer")
            if isinstance(vr, dict):
                vid = vr.get("videoId")
                thumbs = (vr.get("thumbnail") or {}).get("thumbnails") or []
                title = (((vr.get("title") or {}).get("runs") or [{}])[0].get("text")) or keyword
                if vid and vid not in video_ids:
                    video_ids.add(vid)
                    url = None
                    for t in reversed(thumbs):
                        u = t.get("url") or ""
                        if u.startswith("http"):
                            url = u
                            break
                    if url:
                        url = url.split("?")[0]
                        if url not in seen:
                            seen.add(url)
                            items.append({"url": url, "title": title, "width": None, "height": None})
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(data)
    return items[:per_page]










def _direct_session():
    """国内站直连 session（不走环境代理）"""
    s = requests.Session()
    s.trust_env = False
    s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"})
    return s


_xiurenai_cache = {}


def _interleave(pairs):
    """把 (group, url) 对按图集交错排列，让每页混合多个图集"""
    groups = {}
    order = []
    for g, u in pairs:
        if g not in groups:
            groups[g] = []
            order.append(g)
        groups[g].append(u)
    flat = []
    i = 0
    while True:
        got = False
        for g in order:
            if i < len(groups[g]):
                flat.append((g, groups[g][i]))
                got = True
        if not got:
            break
        i += 1
    return flat


def search_xiurenai_page(keyword, page, per_page=20):
    """xiurenai.com: 秀人网写真，搜索图集并返回图集内高清大图（国内直连）"""
    global _xiurenai_cache
    if keyword not in _xiurenai_cache:
        s = _direct_session()
        # 站内搜索已改成 POST 表单 /e/search/index.php；旧的首页 ?s=关键词 会直接回首页（解析到 0 张）
        try:
            r = s.post(
                "https://www.xiurenai.com/e/search/index.php",
                data={
                    "keyboard": keyword,
                    "tbname": "news",
                    "tempid": "1",
                    "show": "title,smalltext",
                    "andor": "or",
                },
                timeout=25,
            )
        except Exception as e:
            raise ValueError(f"秀人网访问失败: {e}") from e
        detail_links = []
        # 文章链接现在是相对路径（/jigou/xiuren/1674201.html），绝对/相对两种都要吃
        for m in re.finditer(
            r'href=["\']((?:https?://www\.xiurenai\.com)?/[^"\'\s]*\d+\.html)["\']', r.text
        ):
            href = urljoin("https://www.xiurenai.com/", m.group(1))
            if href not in detail_links:
                detail_links.append(href)
        all_imgs = []
        for dl in detail_links[:10]:
            try:
                dr = s.get(dl, timeout=25)
            except Exception:
                continue
            for m in re.finditer(
                r'<img[^>]+(?:src|data-src|data-original)=["\']([^"\']+\.(?:jpg|jpeg|png|webp))["\']',
                dr.text,
                re.I,
            ):
                u = urljoin(dl, m.group(1))
                if any(k in u.lower() for k in ("/skin/", "/static/", "/style/", "logo")):
                    continue
                if (dl, u) not in all_imgs:
                    all_imgs.append((dl, u))
            if not all_imgs:
                for m in re.finditer(r'(https?://xr\.afxfl\.com[^"\']+\.(?:jpg|jpeg|png|webp))', dr.text, re.I):
                    u = m.group(1)
                    if (dl, u) not in all_imgs:
                        all_imgs.append((dl, u))
        _xiurenai_cache[keyword] = _interleave(all_imgs)
    pairs = _xiurenai_cache[keyword]
    start = max(page - 1, 0) * per_page
    slice_ = pairs[start : start + per_page]
    return [{"url": u, "title": keyword, "width": None, "height": None, "group": dl} for dl, u in slice_]










def search_foamgirl_page(keyword, page, per_page=20):
    """foamgirl.net: 亚洲性感写真，去掉缩略后缀拿原图"""
    try:
        r = http_get("https://foamgirl.net/", params={"s": keyword}, timeout=25)
    except Exception as e:
        raise ValueError(f"FoamGirl 访问失败: {e}") from e
    items = []
    seen = set()
    for m in re.finditer(r'<img[^>]+(?:src|data-src|data-original)="(https?://cdn\.foamgirl\.net[^"]+)"', r.text):
        u = m.group(1).split("!")[0]
        if u in seen:
            continue
        seen.add(u)
        items.append({"url": u, "title": keyword, "width": None, "height": None})
        if len(items) >= per_page:
            break
    return items


def search_pornhub_page(keyword, page, per_page=20):
    """Pornhub: Cloudflare 反爬, 尽力尝试"""
    try:
        r = http_get(
            "https://www.pornhub.com/video/search",
            params={"search": keyword, "page": page + 1},
            retries=1,
        )
    except Exception as e:
        raise ValueError(f"Pornhub 访问失败(可能有 Cloudflare 风控): {e}") from e
    items = []
    seen = set()
    cards = re.findall(r'<li class="pcVideoListItem.*?</li>', r.text, re.S)
    for card in cards:
        m = re.search(r'<img[^>]+src="(https?://[^"]+)"', card)
        if not m:
            continue
        u = m.group(1)
        if (
            u in seen
            or "pix-cdn77.phncdn.com" in u
            or "/images/categories/" in u
            or "/www-static/" in u
        ):
            continue
        seen.add(u)
        items.append({"url": u, "title": keyword, "width": None, "height": None})
        if len(items) >= per_page:
            break
    return items[:per_page]


def search_pornhub_albums_page(keyword, page, per_page=20):
    """cn.pornhub.com/albums: Pornhub 图集，进图集提取大图。

    搜索页本身带封面图；云端经中转单次请求可能超时，先直接返回搜索页封面，
    再尝试进图集详情页补全（详情页失败也不影响已拿到的结果）。
    """
    try:
        r = http_get("https://cn.pornhub.com/albums", params={"search": keyword}, timeout=25, retries=2)
    except Exception as e:
        raise ValueError(f"Pornhub 图集访问失败: {e}") from e
    html = r.text
    albums = list(dict.fromkeys(re.findall(r'href="(/album/\d+)"', html, re.I)))[:8]
    items = []
    seen = set()
    # 1) 先从搜索页的图集卡片里提取封面（稳定、单次请求）
    for m in re.finditer(
        r'<a[^>]+href="(/album/\d+)"[^>]*>(.*?)</a>', html, re.S | re.I
    ):
        ap, block = m.group(1), m.group(2)
        im = re.search(r'<img[^>]+(?:src|data-src|data-image)="(https?://(?:pix-fl|ei\.phncdn|ci\.phncdn)[^"]+)"[^>]*alt="([^"]*)"', block, re.S | re.I)
        if not im:
            im = re.search(r'<img[^>]+(?:src|data-src|data-image)="(https?://(?:pix-fl|ei\.phncdn|ci\.phncdn)[^"]+)"', block, re.S | re.I)
        if not im:
            continue
        u = im.group(1)
        if u in seen or "/thumb" in u or "www-static" in u or "/images/" in u or "/pics/sites/" in u:
            continue
        seen.add(u)
        title = ""
        tm = re.search(r'title="([^"]+)"', block)
        if tm:
            title = _html_mod_unescape(tm.group(1))
        if not title and im.lastindex and im.lastindex >= 2:
            title = _html_mod_unescape(im.group(2))
        items.append({"url": u, "title": (title or keyword)[:100], "width": None, "height": None, "group": ap})
        if len(items) >= per_page:
            break
    if items:
        return items
    # 2) 搜索页没有可用封面时，再进图集详情页提取大图
    for ap in albums:
        try:
            ar = http_get("https://cn.pornhub.com" + ap, timeout=20, retries=1)
        except Exception:
            continue
        title_m = re.search(r'<title>(.*?)</title>', ar.text, re.S)
        title = _html_mod_unescape(re.sub(r"\s+", " ", title_m.group(1)).strip())[:100] if title_m else keyword
        for m in re.finditer(r'<img[^>]+(?:src|data-src|data-image)="(https?://(?:pix-fl|ei\.phncdn|ci\.phncdn)[^"]+)"', ar.text):
            u = m.group(1)
            if u in seen or "/thumb" in u or "www-static" in u or "/images/" in u or "/pics/sites/" in u:
                continue
            seen.add(u)
            items.append({"url": u, "title": title, "width": None, "height": None, "group": ap})
            if len(items) >= per_page:
                break
        if len(items) >= per_page:
            break
    return items


def _html_mod_unescape(s):
    try:
        import html as _html

        return _html.unescape(s or "")
    except Exception:
        return s or ""


def search_pornpics_page(keyword, page, per_page=20):
    """pornpics.com: 色情图片搜索"""
    try:
        r = http_get("https://www.pornpics.com/", params={"q": keyword}, timeout=25, retries=2)
    except Exception as e:
        raise ValueError(f"Pornpics 访问失败: {e}") from e
    items = []
    seen = set()
    for m in re.finditer(r'<img[^>]+(?:src|data-src)="(https?://cdni\.pornpics\.com[^"]+)"[^>]*alt="([^"]*)"', r.text):
        u, alt = m.group(1), m.group(2)
        if u in seen:
            continue
        seen.add(u)
        items.append({"url": u, "title": alt or keyword, "width": None, "height": None})
        if len(items) >= per_page:
            break
    return items


def search_newpornpics_page(keyword, page, per_page=20):
    """newpornpics.com: 高清porn图片站 (explore/关键词)，返回大量高清图，结构清晰"""
    kw = keyword.replace(" ", "-").lower()
    url = f"https://newpornpics.com/explore/{kw}/"
    try:
        r = http_get(url, timeout=25, retries=2)
    except Exception as e:
        # 如果explore失败，尝试带参数形式
        try:
            r = http_get("https://newpornpics.com/?q=" + keyword, timeout=25)
        except Exception as e2:
            raise ValueError(f"NewPornPics 访问失败: {e}") from e
    if r.status_code != 200:
        raise ValueError(f"NewPornPics 返回 {r.status_code}")
    items = []
    seen = set()
    # 提取 cdni.newpornpics.com 的高清图 + alt/title
    for m in re.finditer(r'(?:data-src|src)=["\']([^"\']*cdni\.newpornpics\.com[^"\']+?\.(?:jpg|jpeg|webp|png))["\'][^>]*?(?:alt=["\']([^"\']{5,120}))?', r.text, re.I):
        u = m.group(1)
        title = (m.group(2) or keyword).strip() if m.group(2) else keyword
        if u in seen or any(x in u.lower() for x in ("logo", "favicon", "blank", "pixel")):
            continue
        seen.add(u)
        items.append({
            "url": u,
            "title": title[:140],
            "width": None,
            "height": None,
            "pageUrl": url
        })
        if len(items) >= per_page * 3:  # 多采集一些，支持分页
            break
    start = max(page, 0) * per_page
    return items[start:start + per_page]


def search_meirenhu_page(keyword, page, per_page=20):
    """meirenhu.com(美人湖): 中文写真，搜索 /s/关键词.html，支持分页 -2.html"""
    enc = quote(keyword)
    if page <= 0:
        url = f"https://www.meirenhu.com/s/{enc}.html"
    else:
        url = f"https://www.meirenhu.com/s/{enc}-{page + 1}.html"
    try:
        r = http_get(url, timeout=25, retries=2)
    except Exception as e:
        raise ValueError(f"美人湖访问失败: {e}") from e
    if r.status_code != 200:
        raise ValueError(f"美人湖返回 {r.status_code}")
    items = []
    seen = set()
    pattern = re.compile(
        r'<li[^>]*class="[^"]*i_list[^"]*"[^>]*>\s*<a href="(/pic/\d+\.html)"[^>]*>\s*'
        r'<img[^>]+data-src="([^"]+)"[^>]*alt="([^"]*)"[^>]*>.*?'
        r'(?:<div class="meta-title">(.*?)</div>)?',
        re.S,
    )
    for m in pattern.finditer(r.text):
        href, img_url, alt, meta = m.group(1), m.group(2), m.group(3), m.group(4) or ""
        title = html.unescape(re.sub(r"<[^>]+>", "", meta)).strip() or html.unescape(alt).strip() or keyword
        img_url = html.unescape(img_url)
        if img_url.startswith("//"):
            img_url = "https:" + img_url
        if img_url in seen:
            continue
        seen.add(img_url)
        items.append({
            "url": img_url,
            "title": title[:140],
            "width": None,
            "height": None,
            "group": "https://www.meirenhu.com" + href,
            "pageUrl": "https://www.meirenhu.com" + href,
        })
        if len(items) >= per_page:
            break
    if not items:
        raise ValueError("美人湖没有搜索到结果")
    return items


def search_ddtuku_page(keyword, page, per_page=20):
    """ddtuku.com(大东图库): 中文写真，搜索 /?s=关键词，取封面图与相册链接"""
    try:
        r = http_get("https://www.ddtuku.com/", params={"s": keyword}, timeout=25, retries=2)
    except Exception as e:
        raise ValueError(f"大东图库访问失败: {e}") from e
    if r.status_code != 200:
        raise ValueError(f"大东图库返回 {r.status_code}")
    items = []
    seen = set()
    pattern = re.compile(
        r'<a[^>]+href="(https://www\.05mm3a\.cc/album/[^"]+)"[^>]*>\s*'
        r'<img[^>]+(?:src|data-src)="(https://img\.05mm3a\.cc/[^"]+)"[^>]*alt="([^"]*)"',
        re.S,
    )
    for m in pattern.finditer(r.text):
        album, img_url, alt = m.group(1), m.group(2), m.group(3)
        title = html.unescape(alt).strip() or keyword
        if img_url in seen:
            continue
        seen.add(img_url)
        items.append({
            "url": img_url,
            "title": title[:140],
            "width": None,
            "height": None,
            "group": album,
            "pageUrl": album,
        })
        if len(items) >= per_page:
            break
    if not items:
        raise ValueError("大东图库没有搜索到结果")
    return items


def search_pictoa_page(keyword, page, per_page=20):
    """pictoa.com: 欧美大型图库，/?s=关键词&p=页码"""
    params = {"s": keyword}
    if page > 0:
        params["p"] = page + 1
    try:
        r = http_get("https://www.pictoa.com/", params=params, timeout=25, retries=2)
    except Exception as e:
        raise ValueError(f"Pictoa 访问失败: {e}") from e
    if r.status_code != 200:
        raise ValueError(f"Pictoa 返回 {r.status_code}")
    items = []
    seen = set()
    for m in re.finditer(r'<img\b[^>]+data-lazy-src="(https://t\d*\.pictoa\.com/[^"]+)"[^>]*>', r.text):
        img_url = m.group(1)
        tag = m.group(0)
        alt_m = re.search(r'alt="([^"]*)"', tag)
        title = html.unescape(alt_m.group(1)).strip() if alt_m else keyword
        # 相册链接在 img 前面的 <a href="...">
        pre = r.text[max(0, m.start() - 600):m.start()]
        hrefs = re.findall(r'href="(https://www\.pictoa\.com/albums/[^"]+)"', pre)
        album = hrefs[-1] if hrefs else r.url
        if img_url in seen:
            continue
        seen.add(img_url)
        items.append({
            "url": img_url,
            "title": title[:140],
            "width": None,
            "height": None,
            "group": album,
            "pageUrl": album,
        })
        if len(items) >= per_page:
            break
    if not items:
        raise ValueError("Pictoa 没有搜索到结果")
    return items


def search_nsfwxxx_page(keyword, page, per_page=20):
    """nsfw.xxx: 用户图集/图片，/?s=关键词&page=页码"""
    params = {"s": keyword}
    if page > 0:
        params["page"] = page + 1
    try:
        r = http_get("https://nsfw.xxx/", params=params, timeout=25, retries=2)
    except Exception as e:
        raise ValueError(f"NSFW.xxx 访问失败: {e}") from e
    if r.status_code != 200:
        raise ValueError(f"NSFW.xxx 返回 {r.status_code}")
    items = []
    seen = set()
    pattern = re.compile(
        r'<img[^>]+src="(https://cdn\d+\.nsfw\.xxx/photo/\d+/[^"]+?\.jpg)"[^>]*alt="([^"]*)"',
        re.S,
    )
    for m in pattern.finditer(r.text):
        img_url, alt = m.group(1), m.group(2)
        img_url = img_url.replace("/photo/300/", "/photo/480/")
        title = html.unescape(alt).strip() or keyword
        if img_url in seen:
            continue
        seen.add(img_url)
        items.append({
            "url": img_url,
            "title": title[:140],
            "width": None,
            "height": None,
            "pageUrl": r.url,
        })
        if len(items) >= per_page:
            break
    if not items:
        raise ValueError("NSFW.xxx 没有搜索到结果")
    return items


def search_xiaohun5_page(keyword, page, per_page=20):
    """xiaohun5.com(销魂屋): 中文写真，WordPress 搜索 /?s=关键词&分页 /page/N/"""
    if page <= 0:
        url = "https://www.xiaohun5.com/"
    else:
        url = f"https://www.xiaohun5.com/page/{page + 1}/"
    try:
        r = http_get(url, params={"s": keyword}, timeout=25, retries=2)
    except Exception as e:
        raise ValueError(f"销魂屋访问失败: {e}") from e
    if r.status_code != 200:
        raise ValueError(f"销魂屋返回 {r.status_code}")
    items = []
    seen = set()
    for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>\s*<img[^>]+>', r.text, re.S):
        href, tag = m.group(1), m.group(0)
        src_m = (
            re.search(r'data-lazy-src="([^"]+)"', tag)
            or re.search(r'data-src="([^"]+)"', tag)
            or re.search(r'\bsrc="([^"]+)"', tag)
        )
        if not src_m:
            continue
        img_url = html.unescape(src_m.group(1))
        if not img_url.startswith(("http://", "https://")):
            continue
        low = img_url.lower()
        if any(x in low for x in ("logo", "favicon", "avatar", "blank", "pixel", "load.gif")):
            continue
        if not re.search(r"\.(?:jpg|jpeg|png|webp|gif)(?:\?|$)", low):
            continue
        if img_url in seen:
            continue
        seen.add(img_url)
        alt_m = re.search(r'alt="([^"]*)"', tag)
        title = html.unescape(alt_m.group(1)).strip() if alt_m else ""
        page_url = urljoin("https://www.xiaohun5.com/", html.unescape(href))
        items.append({
            "url": img_url,
            "title": (title or keyword)[:140],
            "width": None,
            "height": None,
            "group": page_url,
            "pageUrl": page_url,
        })
        if len(items) >= per_page:
            break
    if not items:
        raise ValueError("销魂屋没有搜索到结果")
    return items


def search_konachan_page(keyword, page, per_page=20):
    """konachan.net: 二次元插画图库 JSON API（konachan.com 有 Cloudflare，用 .net 镜像）"""
    tag = re.sub(r"\s+", "_", (keyword or "").strip().lower())
    params = {"tags": tag, "limit": per_page, "page": page + 1}
    try:
        r = http_get("https://konachan.net/post.json", params=params, timeout=25, retries=2)
    except Exception as e:
        raise ValueError(f"Konachan 访问失败: {e}") from e
    if r.status_code != 200:
        raise ValueError(f"Konachan 返回 {r.status_code}")
    try:
        arr = r.json()
    except Exception as e:
        raise ValueError(f"Konachan 响应解析失败: {e}") from e
    items = []
    seen = set()
    for p in arr if isinstance(arr, list) else []:
        img_url = p.get("sample_url") or p.get("jpeg_url") or p.get("file_url")
        if not img_url:
            continue
        img_url = img_url.replace(" ", "%20")
        if img_url in seen:
            continue
        seen.add(img_url)
        tags = (p.get("tags") or "").split()
        title = " ".join(tags[:6])[:120] or f"konachan #{p.get('id', '')}"
        post_url = f"https://konachan.net/post/show/{p.get('id', '')}"
        items.append({
            "url": img_url,
            "title": title,
            "width": p.get("sample_width") or p.get("width"),
            "height": p.get("sample_height") or p.get("height"),
            "group": post_url,
            "pageUrl": post_url,
        })
        if len(items) >= per_page:
            break
    return items


def search_05mm3a_page(keyword, page, per_page=20):
    """05mm3a.cc: 0505写真图库，搜索 /search?q=关键词"""
    if page > 0:
        # 第 2 页起需会员（跳转 /rsso/rupgrade），仅第一页可用
        return []
    try:
        r = http_get("https://www.05mm3a.cc/search", params={"q": keyword}, timeout=25, retries=2)
    except Exception as e:
        raise ValueError(f"0505写真访问失败: {e}") from e
    if r.status_code != 200:
        raise ValueError(f"0505写真返回 {r.status_code}")
    text = r.content.decode("utf-8", "replace") if isinstance(r.content, bytes) else r.text
    items = []
    seen = set()
    pattern = re.compile(
        r'<a[^>]+href="(/album/[^"]+)"[^>]*>\s*<img[^>]+src="(https://img\.mm3i\.cc/[^"]+)"[^>]*alt="([^"]*)"',
        re.S,
    )
    for m in pattern.finditer(text):
        href, img_url, alt = m.group(1), m.group(2), m.group(3) or ""
        if img_url in seen:
            continue
        seen.add(img_url)
        album_url = "https://www.05mm3a.cc" + html.unescape(href)
        items.append({
            "url": html.unescape(img_url),
            "title": (html.unescape(alt).strip() or keyword)[:140],
            "width": None,
            "height": None,
            "group": album_url,
            "pageUrl": album_url,
        })
        if len(items) >= per_page:
            break
    if not items:
        raise ValueError("0505写真没有搜索到结果")
    return items


def search_xiutuws_page(keyword, page, per_page=20):
    """xiutuws.com(秀图网): 中文写真图库，搜索 /?s=关键词；分页 /search/关键词/page/N"""
    if page <= 0:
        url = "https://www.xiutuws.com/"
        kw_params = {"s": keyword}
    else:
        url = f"https://www.xiutuws.com/search/{quote(keyword)}/page/{page + 1}"
        kw_params = None
    try:
        r = http_get(url, params=kw_params, timeout=25, retries=2)
    except Exception as e:
        raise ValueError(f"秀图网访问失败: {e}") from e
    if r.status_code != 200:
        raise ValueError(f"秀图网返回 {r.status_code}")
    text = r.content.decode("utf-8", "replace") if isinstance(r.content, bytes) else r.text
    items = []
    seen = set()
    for m in re.finditer(r'<li[^>]+class="wp-block-post[^"]*"[^>]*>(.*?)</li>', text, re.S):
        seg = m.group(1)
        link_m = re.search(r'<a[^>]+href="([^"]+)"', seg)
        img_m = re.search(r'<img[^>]+data-src="([^"]+)"', seg) or re.search(r'<img[^>]+src="([^"]+)"', seg)
        if not link_m or not img_m:
            continue
        href = html.unescape(link_m.group(1))
        img_url = html.unescape(img_m.group(1))
        if img_url.startswith("//"):
            img_url = "https:" + img_url
        if img_url.startswith("/"):
            img_url = "https://www.xiutuws.com" + img_url
        if not img_url.startswith(("http://", "https://")):
            continue
        low = img_url.lower()
        if "load.gif" in low or any(x in low for x in ("logo", "favicon", "avatar", "blank", "pixel")):
            continue
        if img_url in seen:
            continue
        seen.add(img_url)
        title_m = re.search(r'wp-block-post-title[^>]*>\s*<a[^>]*>(.*?)</a>', seg, re.S)
        title = html.unescape(re.sub(r"<[^>]+>", "", title_m.group(1))).strip() if title_m else ""
        page_url = urljoin("https://www.xiutuws.com/", href)
        items.append({
            "url": img_url,
            "title": (title or keyword)[:140],
            "width": None,
            "height": None,
            "group": page_url,
            "pageUrl": page_url,
        })
        if len(items) >= per_page:
            break
    if not items:
        raise ValueError("秀图网没有搜索到结果")
    return items


def search_photos18_page(keyword, page, per_page=20):
    """photos18.com: 色情图片搜索"""
    try:
        r = http_get("https://www.photos18.com/", params={"q": keyword}, timeout=25)
    except Exception as e:
        raise ValueError(f"Photos18 访问失败: {e}") from e
    items = []
    seen = set()
    for m in re.finditer(r'<img[^>]+(?:src|data-src)="(/images/node/[^"]+)"', r.text):
        p = m.group(1).split("?")[0]
        u = "https://www.photos18.com" + p
        if u in seen:
            continue
        seen.add(u)
        items.append({"url": u, "title": keyword, "width": None, "height": None})
        if len(items) >= per_page:
            break
    return items


def search_xxknit_page(keyword, page, per_page=20):
    """xx.knit.bid (爱妹国写真/Cosplay): SSR 搜索，返回图集封面图"""
    url = f"https://xx.knit.bid/zh-hant/search/?s={requests.utils.quote(keyword)}"
    try:
        r = http_get(url, timeout=25, retries=2)
        if r.status_code != 200:
            raise ValueError(f"xx.knit.bid 返回 {r.status_code}")
    except Exception as e:
        raise ValueError(f"xx.knit.bid 访问失败: {e}") from e

    items = []
    cards = re.findall(r'<a\s+href="(/zh-hant/topic/[^"]+)"[^>]*>(.*?)</a>', r.text, re.S)
    for href, body in cards:
        m = re.search(r'<img[^>]+src="([^"]+)"[^>]*width="(\d+)"[^>]*height="(\d+)"', body)
        if not m:
            continue
        img_url = m.group(1)
        if img_url.startswith("/"):
            img_url = "https://xx.knit.bid" + img_url
        title_match = re.search(r'<strong[^>]*class="[^"]*topic-entry-title[^"]*"[^>]*>([^<]+)</strong>', body)
        title = (title_match.group(1).strip() if title_match else keyword)
        width = int(m.group(2))
        height = int(m.group(3))
        items.append({"url": img_url, "title": title, "width": width, "height": height, "group": href})
        if len(items) >= per_page:
            break
    return items


def search_unsplash_page(keyword, page, api_key, per_page=20):
    """Unsplash: 官方 API (需 key), 无 key 时尝试站内 napi"""
    if api_key:
        try:
            r = http_get(
                "https://api.unsplash.com/search/photos",
                params={"query": keyword, "page": page, "per_page": per_page},
                headers={**HEADERS, "Authorization": f"Client-ID {api_key}"},
                retries=2,
            )
        except Exception as e:
            raise ValueError(f"Unsplash API 访问失败: {e}") from e
        items = []
        for hit in r.json().get("results") or []:
            urls = hit.get("urls") or {}
            url = urls.get("full") or urls.get("regular") or ""
            if url:
                items.append(
                    {
                        "url": url,
                        "title": hit.get("alt_description") or keyword,
                        "width": hit.get("width"),
                        "height": hit.get("height"),
                    }
                )
        return items
    last = None
    data = None
    try:
        r = http_get_browser(
            "https://unsplash.com/napi/search/photos",
            params={"query": keyword, "page": page, "per_page": per_page, "xp": ""},
            retries=2,
        )
        if "within.website" in str(getattr(r, "url", "")):
            raise ValueError("被 Anubis 防护墙拦截")
        data = r.json()
    except Exception as e:
        last = e
    if data is None:
        items = _serp_stock(
            f"unsplash {_en_keyword(keyword)}",
            ("images.unsplash.com", "plus.unsplash.com"),
            r"/photo-[0-9a-f-]+$",
        )
        if items:
            return items
        raise ValueError(
            f"Unsplash 站内接口被拦截且 Bing 兜底无结果: {last}（可配置 UNSPLASH_KEY 走官方 API）"
        ) from last
    items = []
    for hit in (data.get("results") or []):
        urls = hit.get("urls") or {}
        url = urls.get("full") or urls.get("regular") or ""
        if url:
            items.append(
                {
                    "url": url,
                    "title": hit.get("alt_description") or keyword,
                    "width": hit.get("width"),
                    "height": hit.get("height"),
                }
            )
    if not items:
        items = _serp_stock(
            f"unsplash {_en_keyword(keyword)}",
            ("images.unsplash.com", "plus.unsplash.com"),
            r"/photo-[0-9a-f-]+$",
        )
    if not items:
        raise ValueError("Unsplash 无结果，可能被防护墙拦截（可配置 UNSPLASH_KEY 走官方 API）")
    return items


def search_twitter_page(keyword, page, per_page=20):
    """Twitter/X: 需登录, 仅尝试公开页图提取"""
    try:
        r = http_get(
            "https://x.com/search",
            params={"q": keyword, "f": "image"},
            retries=1,
        )
    except Exception as e:
        raise ValueError(f"Twitter/X 访问失败: {e}") from e
    low = r.text[:3000].lower()
    if "login" in r.url.lower() or "to get started" in low or "auth/login" in low:
        raise ValueError("Twitter/X 需要登录, 无法爬取; 可用「自定义网址」抓取公开帖文内图片")
    items = []
    seen = set()
    for m in re.finditer(r'<img[^>]+src="(https?://pbs\.twimg\.com[^"]+)"', r.text):
        u = m.group(1)
        if u in seen:
            continue
        seen.add(u)
        items.append({"url": u, "title": keyword, "width": None, "height": None})
    return items[:per_page]


def search_pixiv_page(keyword, page, per_page=20):
    """Pixiv 插画: cookie + AJAX 站内搜索 (需要 PIXIV_PHPSESSID, R18 需登录)"""
    from pixiv_svc import search_pixiv

    items = search_pixiv(keyword, max(page - 1, 0) + 1, per_page)
    # 搜索结果给的是 250px 缩略/方形图，换成 img-master 1200px 大图（同域，Referer 不变）
    for it in items:
        u = it.get("url") or ""
        m = re.match(
            r"https://i\.pximg\.net/c/[^/]+/(?:(?:custom-)?thumb|img-master)/img/(.+?)"
            r"(?:_(?:custom|square|master)\d+)?(\.\w+)$",
            u,
        )
        if m:
            it["url"] = f"https://i.pximg.net/img-master/img/{m.group(1)}_master1200{m.group(2)}"
    return items


def search_anime_pictures_page(keyword, page, per_page=20):
    """Anime-Pictures: 日系动漫壁纸站 (SvelteKit SPA, 需 curl_cffi 模拟 Chrome 访问海外)"""
    try:
        from curl_cffi import requests as cr

        try:
            from env_utils import proxies as _proxies

            proxies = _proxies()
        except Exception:
            proxies = None
        r = cr.get(
            "https://anime-pictures.net/pictures/view_posts/0",
            params={"lang": "zh-cn", "search_tag": keyword, "page": page - 1},
            impersonate="chrome131",
            timeout=25,
            proxies=proxies,
        )
        if r.status_code != 200:
            raise ValueError(f"Anime-Pictures 返回 {r.status_code}")
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(f"Anime-Pictures 访问失败(可能需要代理): {e}") from e
    items = []
    seen = set()
    # 每张图: <div class="img-block" data-pubtime> 内含 posts/{id} 链接、_bp.avif 大图、
    # _cp.avif 缩略图与 alt="动漫图片 {W}x{H}"。按块解析保证 id/图/尺寸一一对应。
    for blk in re.findall(
        r'<div class="img-block[^"]*"[^>]*>(.*?)</div></div>', r.text, re.S
    ):
        m_bp = re.search(r'(https://opreviews\.anime-pictures\.net/\w{3}/(\w{32})_bp\.avif)', blk)
        m_cp = re.search(r'(https://opreviews\.anime-pictures\.net/\w{3}/(\w{32})_cp\.avif)', blk)
        m_id = re.search(r'\./posts/(\d+)', blk)
        m_dim = re.search(r'<img alt="动漫图片 (\d+)x(\d+)"', blk)
        url = (m_bp or m_cp).group(1)
        if url in seen:
            continue
        seen.add(url)
        items.append(
            {
                "url": url,
                "title": keyword,
                "width": int(m_dim.group(1)) if m_dim else None,
                "height": int(m_dim.group(2)) if m_dim else None,
                "hash": (m_bp or m_cp).group(2),
                "post_id": m_id.group(1) if m_id else None,
                "site": "anime-pictures",
            }
        )
    return items[:per_page]


def search_meitulu_page(keyword, page, per_page=20):
    """meitulu.me: 美图录，关键词搜索返回图集封面图（直连）"""
    try:
        r = http_get(
            "https://meitulu.me/search",
            params={"q": keyword},
            timeout=25,
        )
    except Exception as e:
        raise ValueError(f"美图录访问失败: {e}") from e
    items = []
    seen = set()
    for m in re.finditer(r'href="(/item/[^"]+)"[^>]*>\s*<img[^>]+src="(/poster/[^"]+)"', r.text):
        ih, p = m.group(1), m.group(2)
        if p in seen:
            continue
        seen.add(p)
        items.append({"url": "https://meitulu.me" + p, "title": keyword, "width": None, "height": None, "group": ih})
        if len(items) >= per_page:
            break
    return items


_xsnvshen_cache = {}


_XSNVSHEN_BASE = "https://www.xsnvshen.com"


def _xsnvshen_sess():
    s = requests.Session()
    s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"})
    try:
        s.get(_XSNVSHEN_BASE + "/", timeout=15, proxies=_pick_proxies(_XSNVSHEN_BASE + "/"))
    except Exception:
        pass
    return s


def search_xsnvshen_page(keyword, page, per_page=20):
    """xsnvshen.com: 秀色女神，按关键词匹配图集并返回图集内所有大图（需 session cookie）"""
    global _xsnvshen_cache
    if keyword not in _xsnvshen_cache:
        s = _xsnvshen_sess()
        album_ids = []
        titles = {}
        for list_url in (_XSNVSHEN_BASE + "/album/", _XSNVSHEN_BASE + "/album/hd/"):
            try:
                r = s.get(list_url, timeout=20, proxies=_pick_proxies(list_url))
            except Exception as e:
                raise ValueError(f"秀色女神访问失败: {e}") from e
            # 站点整站挂了防沉迷拦截页（404 + <title>防沉迷提示</title>）时明确提示
            if "防沉迷" in r.text[:3000]:
                raise ValueError("秀色女神整站返回防沉迷提示页(404)，该源暂不可用")
            if r.status_code != 200:
                raise ValueError(f"秀色女神列表页异常(HTTP {r.status_code})")
            for m in re.finditer(r'<a\b([^>]*\bhref="(/album/\d+)"[^>]*)>', r.text, re.S):
                attrs, href = m.group(1), m.group(2)
                tm = re.search(r'\btitle="([^"]*)"', attrs)
                title = tm.group(1) if tm else ""
                if not title:
                    continue
                if keyword in title or keyword.lower() in title.lower():
                    if href not in titles:
                        titles[href] = title
                        album_ids.append(href)
        album_ids = list(dict.fromkeys(album_ids))[:8]
        all_imgs = []
        for ap in album_ids:
            album_url = _XSNVSHEN_BASE + ap
            try:
                ar = s.get(album_url, timeout=20, proxies=_pick_proxies(album_url))
            except Exception:
                continue
            seen_local = set()
            for tag in re.finditer(r"<img\b[^>]*>", ar.text, re.I):
                tag_s = tag.group(0)
                mm = re.search(r"(?:data-original|data-src|src)=['\"]([^'\"]+)['\"]", tag_s, re.I)
                if not mm:
                    continue
                u = mm.group(1)
                low = u.lower()
                if "/thumb_" in low or "logo" in low or "icon" in low or "/res." in low:
                    continue
                if not re.search(r"\.(?:jpg|jpeg|png|webp|gif)(?:\?|$)", low) and "/album/" not in low:
                    continue
                if u.startswith("//"):
                    u = "https:" + u
                if u in seen_local:
                    continue
                seen_local.add(u)
                all_imgs.append((ap, u))
        _xsnvshen_cache[keyword] = _interleave(all_imgs)
    pairs = _xsnvshen_cache[keyword]
    start = max(page - 1, 0) * per_page
    slice_ = pairs[start : start + per_page]
    return [{"url": u, "title": keyword, "width": None, "height": None, "group": ap} for ap, u in slice_]


def search_maccms_pic_page(keyword, page, per_page=20, count=None):
    """hhe62 美图源：关键词匹配分类列表标题，取图集全部图片交错返回"""
    from maccms_svc import search_pic

    return search_pic(keyword, page, per_page, count=count)


def fetch_page_images(url):
    """抓取任意网页, 提取页面内的图片链接"""
    if not url.startswith(("http://", "https://")):
        raise ValueError("无效的网址")
    r = http_get(url, timeout=20, retries=1)
    text = r.text
    items = []
    seen = set()
    candidates = []
    for m in re.finditer(r'<img[^>]+>', text, re.I):
        tag = m.group(0)
        src = ""
        mm = re.search(r'srcset="([^"]+)"', tag)
        if mm:
            first = mm.group(1).split(",")[0].strip().split(" ")[0]
            src = first
        if not src:
            mm = re.search(r'src="([^"]+)"', tag)
            if mm:
                src = mm.group(1)
        if not src:
            continue
        import urllib.parse as _up

        if src.startswith("//"):
            src = "https:" + src
        elif src.startswith("/"):
            src = _up.urljoin(url, src)
        elif src.startswith("data:"):
            continue
        if not src.startswith(("http://", "https://")):
            continue
        low = src.lower()
        if not any(low.endswith(e) for e in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")):
            if "?" not in low and "/" not in low:
                continue
        if any(d in low for d in ("pixel", "spacer", "blank", "1x1", "tracking", "beacon", "logo")):
            continue
        if src in seen:
            continue
        seen.add(src)
        candidates.append(src)
    for u in candidates:
        items.append({"url": u, "title": "", "width": None, "height": None})
    return items


def passes_filter(item, args):
    if args.min_width and item.get("width") and item["width"] < args.min_width:
        return False
    if args.min_height and item.get("height") and item["height"] < args.min_height:
        return False
    if not args.no_watermark_filter:
        text = (item["url"] + " " + item.get("title", "")).lower()
        if any(m in text for m in WATERMARK_MARKS):
            return False
    return True


def md5_bytes(data):
    return hashlib.md5(data).hexdigest()


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build_existing_hashes(root):
    hashes = set()
    if not os.path.isdir(root):
        return hashes
    for dirpath, _, files in os.walk(root):
        for name in files:
            if name.lower().endswith(IMAGE_EXTS):
                p = os.path.join(dirpath, name)
                try:
                    hashes.add(md5_file(p))
                except OSError:
                    pass
    return hashes


def fetch_image(item):
    r = http_get(item["url"], timeout=25)
    if not r.headers.get("Content-Type", "").startswith("image/"):
        return None
    im = Image.open(BytesIO(r.content))
    im.load()
    fmt = (im.format or "JPEG").lower()
    if fmt == "jpeg":
        fmt = "jpg"
    if fmt not in ("jpg", "png", "gif", "webp", "bmp"):
        fmt = "jpg"
    return r.content, fmt, im.width, im.height


def download_items(items, folder, keyword, source, args, existing_hashes, progress=None):
    seen = set(existing_hashes)
    lock = threading.Lock()
    meta = []
    downloaded = dup = skipped = 0
    idx = 0

    def emit(event):
        if progress:
            progress(event)

    def work(item):
        try:
            result = fetch_image(item)
            if not result:
                return "skip", item
            content, fmt, w, h = result
            digest = md5_bytes(content)
            with lock:
                if len(meta) >= args.count:
                    return "extra", item
                if digest in seen:
                    return "dup", item
                seen.add(digest)
                nonlocal idx
                idx += 1
                ext = "jpeg" if fmt == "jpg" else fmt
                path = os.path.join(folder, f"{keyword}_{source}_{idx:03d}.{ext}")
                with open(path, "wb") as f:
                    f.write(content)
                entry = {
                    "keyword": keyword,
                    "source": source,
                    "url": item["url"],
                    "path": path,
                    "width": w,
                    "height": h,
                    "size_bytes": len(content),
                    "md5": digest,
                }
                meta.append(entry)
                emit({"type": "file", "path": path, "width": w, "height": h})
                return "ok", item
        except Exception:
            return "fail", item

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        it = iter(items)
        pending = set()
        while True:
            while len(pending) < args.workers * 2:
                try:
                    pending.add(pool.submit(work, next(it)))
                except StopIteration:
                    break
            if not pending:
                break
            done, pending = wait(pending, return_when=FIRST_COMPLETED)
            for fut in done:
                status, _ = fut.result()
                if status == "ok":
                    downloaded += 1
                elif status == "dup":
                    dup += 1
                else:
                    skipped += 1
            if downloaded >= args.count:
                break

    emit({"type": "progress", "downloaded": downloaded, "dup": dup, "skipped": skipped})
    return downloaded, dup, skipped, meta


def crawl_keyword(keyword, sources, args, existing_hashes, progress=None):
    def emit(event):
        if progress:
            progress(event)

    total_meta = []
    emit({"type": "log", "msg": f"===== 关键词: {keyword} ====="})
    for source in sources:
        emit({"type": "log", "msg": f"-- 数据源: {source} --"})
        try:
            if source == "bing":
                items = search_bing(keyword, args.count * 3, args.delay)
            elif source == "baidu":
                items = search_baidu(keyword, args.count * 3, args.delay)
            elif source == "pixabay":
                items = search_pixabay(keyword, args.count * 3, args.pixabay_key, args.delay)
            else:
                emit({"type": "log", "msg": f"未知数据源: {source}, 跳过"})
                continue
        except Exception as e:
            emit({"type": "log", "msg": f"搜索失败: {e}"})
            continue

        items = [i for i in items if passes_filter(i, args)]
        emit({"type": "log", "msg": f"候选图片 {len(items)} 张, 开始下载..."})

        folder = os.path.join(args.output, keyword, source)
        os.makedirs(folder, exist_ok=True)

        downloaded, dup, skipped, meta = download_items(
            items, folder, keyword, source, args, existing_hashes, progress=emit
        )
        total_meta.extend(meta)
        existing_hashes.update(m["md5"] for m in meta)
        emit({"type": "log", "msg": f"下载 {downloaded} | 去重跳过 {dup} | 失败/过滤 {skipped}"})

        if meta:
            mfile = os.path.join(folder, "metadata.json")
            with open(mfile, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
            emit({"type": "log", "msg": f"元数据: {mfile}"})

    if total_meta:
        mfile = os.path.join(args.output, keyword, "metadata.json")
        with open(mfile, "w", encoding="utf-8") as f:
            json.dump(total_meta, f, ensure_ascii=False, indent=2)
        emit({"type": "log", "msg": f"汇总元数据: {mfile}"})


def main():
    parser = argparse.ArgumentParser(
        description="多源图片爬取程序: Bing 图片搜索 / 百度图片 / Pixabay"
    )
    parser.add_argument(
        "--keywords", required=True, help="主题关键词, 用逗号分隔, 例如: 猫,狗,日落"
    )
    parser.add_argument(
        "--sites", default="bing,baidu,pixabay", help="数据源, 逗号分隔 (bing,baidu,pixabay)"
    )
    parser.add_argument(
        "--count", type=int, default=100, help="每个关键词每个数据源的目标下载数量 (默认 100)"
    )
    parser.add_argument("--output", default="output", help="保存根目录 (默认 output)")
    parser.add_argument("--min-width", type=int, default=0, help="低于该宽度的图片将被过滤")
    parser.add_argument("--min-height", type=int, default=0, help="低于该高度的图片将被过滤")
    parser.add_argument(
        "--pixabay-key",
        default=os.environ.get("PIXABAY_KEY", ""),
        help="Pixabay 官方 API key, 留空则使用 HTML 解析 (速度较慢)",
    )
    parser.add_argument("--workers", type=int, default=8, help="并发下载线程数 (默认 8)")
    parser.add_argument(
        "--no-watermark-filter", action="store_true", help="关闭水印 URL 过滤"
    )
    parser.add_argument(
        "--no-rescan", action="store_true", help="不扫描已下载图片, 仅本次运行内去重"
    )
    parser.add_argument("--delay", type=float, default=1.0, help="页面抓取间随机延时基数 (秒)")
    args = parser.parse_args()

    keywords = [k.strip() for k in args.keywords.split(",") if k.strip()]
    sources = [s.strip().lower() for s in args.sites.split(",") if s.strip()]
    if not keywords or not sources:
        parser.error("--keywords 和 --sites 不能为空")

    existing_hashes = set()
    if not args.no_rescan:
        print("扫描已下载图片进行跨次去重...")
        existing_hashes = build_existing_hashes(args.output)

    for keyword in keywords:
        crawl_keyword(keyword, sources, args, existing_hashes)

    print("\n全部完成。")


if __name__ == "__main__":
    main()
