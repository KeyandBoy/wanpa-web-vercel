"""UI-free image search core for the Wanpa Mini integration."""

import json
import html
import os
import re
from concurrent.futures import ThreadPoolExecutor, wait
from urllib.parse import urlparse

from _auth import check_token, is_plus_source
from _core import api_search

CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "mini_search_config.json")
SUPPORTED_SOURCES = {
    "bing", "baidu", "so360", "duitang", "sogou", "huaban", "tuchong",
    "google", "yahoo", "pixabay", "unsplash", "openverse", "wikimedia",
    "wallhaven", "wallhere", "yande", "anime-pictures", "pixiv", "giphy",
    "pexels", "pxhere", "xiurenai", "meitulu", "xsnvshen", "cg51", "hhe62",
    "pornhub", "pornhub-albums", "pornpics", "newpornpics", "meirenhu", "ddtuku",
    "pictoa", "nsfwxxx", "xiaohun5", "konachan", "05mm3a", "xiutuws", "photos18",
    "xxknit", "foamgirl", "twitter", "youtube",
}
RANDOM_SOURCES = {"dogceo", "catapi", "bingwp", "bingbg", "picsum"}
WATERMARK_MARKS = ("watermark", "shuiyin", "logo", "mark", "sign")


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        config = json.load(f)
    return validate_config(config)


def validate_config(config):
    if not isinstance(config, dict):
        raise ValueError("Mini 配置必须是 JSON 对象")
    sources = config.get("sources", [])
    if not isinstance(sources, list):
        raise ValueError("sources 必须是数组")
    normalized = []
    for source in sources:
        if not isinstance(source, str):
            raise ValueError("数据源名称必须是字符串")
        name = source.strip().lower()
        if name in RANDOM_SOURCES:
            raise ValueError(f"不允许使用无关键词随机源: {name}")
        if name not in SUPPORTED_SOURCES:
            raise ValueError(f"不支持的数据源: {name}")
        if name not in normalized:
            normalized.append(name)

    def bounded_int(name, default, low, high):
        try:
            val = int(config.get(name, default))
        except (TypeError, ValueError):
            raise ValueError(f"{name} 必须是整数")
        if not low <= val <= high:
            raise ValueError(f"{name} 范围必须为 {low} 到 {high}")
        return val

    return {
        "sources": normalized,
        # Per-source result limit is deliberately fixed by product requirement.
        "perSourceCount": 5,
        "minWidth": bounded_int("minWidth", 0, 0, 12000),
        "minHeight": bounded_int("minHeight", 0, 0, 12000),
        "concurrency": bounded_int("concurrency", 4, 1, 8),
        "watermarkFilter": bool(config.get("watermarkFilter", True)),
        "deduplicate": bool(config.get("deduplicate", True)),
        "timeoutSeconds": bounded_int("timeoutSeconds", 20, 1, 55),
    }


def _valid_image_url(value):
    if not isinstance(value, str) or len(value) > 4096:
        return False
    try:
        parsed = urlparse(value)
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.hostname)


def _normalize_item(item, source):
    def dimension(value):
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            return value
        if isinstance(value, str):
            try:
                return int(value.strip())
            except (TypeError, ValueError):
                return None
        return None

    image_url = item.get("url") or item.get("imageUrl")
    if not _valid_image_url(image_url):
        return None
    page_url = item.get("pageUrl") or item.get("page_url") or item.get("sourceUrl")
    raw_title = item.get("title") or ""
    title = html.unescape(re.sub(r"<[^>]*>", "", str(raw_title)))
    return {
        "id": item.get("id") or image_url,
        "imageUrl": image_url,
        "thumbnailUrl": item.get("thumbnailUrl") or item.get("thumbnail_url") or image_url,
        "title": title,
        "source": source,
        "pageUrl": page_url if _valid_image_url(page_url) else None,
        "width": dimension(item.get("width")),
        "height": dimension(item.get("height")),
    }


def _search_source(keyword, source, config, token):
    if is_plus_source(source) and not check_token(token):
        raise PermissionError("该数据源需要有效的 Plus token")
    # All sources are asked for exactly five results. Sources that paginate
    # internally may return more; filtering and final slicing enforce the cap.
    payload = api_search(keyword, source, 1, count=5)
    candidates = payload.get("items") or []
    results = []
    rejected_size = 0
    rejected_watermark = 0
    for raw in candidates:
        item = _normalize_item(raw, source)
        if not item:
            continue
        if config["watermarkFilter"] and any(
            marker in f'{item["imageUrl"]} {item["title"]}'.lower()
            for marker in WATERMARK_MARKS
        ):
            rejected_watermark += 1
            continue
        width, height = item["width"], item["height"]
        # Unknown dimensions are not fabricated. When a minimum is requested,
        # unknown values cannot be confirmed and are excluded.
        if (
            (config["minWidth"] and (width is None or width < config["minWidth"]))
            or (config["minHeight"] and (height is None or height < config["minHeight"]))
        ):
            rejected_size += 1
            continue
        results.append(item)
    eligible_count = len(results)
    results = results[:config["perSourceCount"]]
    return {
        "source": source,
        "items": results,
        "searched": len(candidates),
        "eligible": eligible_count,
        "returned": len(results),
        "rejectedSize": rejected_size,
        "rejectedWatermark": rejected_watermark,
        "status": (
            "ok" if results else
            "filtered" if candidates else
            "no_results"
        ),
    }


def search_images(keyword, config=None, token="", source_timeout=None):
    keyword = str(keyword or "").strip()
    if not keyword:
        raise ValueError("keyword 不能为空")
    settings = validate_config(config if config is not None else load_config())
    if not settings["sources"]:
        return {
            "items": [],
            "sources": [],
            "summary": {"status": "not_configured", "message": "请先在 mini_search_config.json 配置数据源"},
        }
    timeout = source_timeout or settings["timeoutSeconds"]
    results = []
    source_reports = []
    pool = ThreadPoolExecutor(max_workers=min(settings["concurrency"], len(settings["sources"])))
    futures = {
        pool.submit(_search_source, keyword, source, settings, token): source
        for source in settings["sources"]
    }
    done, pending = wait(futures, timeout=timeout)
    for future in done:
        source = futures[future]
        try:
            report = future.result()
        except Exception as exc:
            report = {"source": source, "items": [], "status": "error", "error": str(exc)}
        source_reports.append(report)
        results.extend(report.get("items", []))
    for future in pending:
        source_reports.append({
            "source": futures[future],
            "items": [],
            "status": "error",
            "error": f"搜索超时（{timeout} 秒）",
        })
        future.cancel()
    # Do not block the endpoint response on a source that exceeded its timeout.
    pool.shutdown(wait=False, cancel_futures=True)
    # De-dup by canonical image URL while preserving source order.
    if settings["deduplicate"]:
        unique = []
        seen = set()
        for item in results:
            key = re.sub(r"#.*$", "", item["imageUrl"]).rstrip("/")
            if key not in seen:
                seen.add(key)
                unique.append(item)
        results = unique
    successes = sum(
        1 for report in source_reports
        if report.get("status") in {"ok", "filtered", "no_results"}
    )
    has_items = bool(results)
    has_filtered = any(
        report.get("status") == "filtered" for report in source_reports
    )
    return {
        "items": results,
        "sources": source_reports,
        "summary": {
            "status": (
                "ok" if has_items else
                "filtered" if has_filtered else
                "no_results" if successes else
                "failed"
            ),
            "sourceCount": len(settings["sources"]),
            "successfulSources": successes,
            "failedSources": len(settings["sources"]) - successes,
            "perSourceLimit": 5,
            "filteredBySize": sum(report.get("rejectedSize", 0) for report in source_reports),
            "filteredByWatermark": sum(report.get("rejectedWatermark", 0) for report in source_reports),
        },
    }
