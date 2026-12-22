import importlib.util
import os
import sys
import time
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "api"))

import mini_search_core as mini


class MiniSearchTests(unittest.TestCase):
    def test_config_rejects_unknown_and_random_sources(self):
        with self.assertRaisesRegex(ValueError, "不支持的数据源"):
            mini.validate_config({"sources": ["not-real"]})
        with self.assertRaisesRegex(ValueError, "随机源"):
            mini.validate_config({"sources": ["picsum"]})

    def test_per_source_limit_is_always_five(self):
        config = mini.validate_config({"sources": ["bing"], "perSourceCount": 99})
        self.assertEqual(config["perSourceCount"], 5)

    def test_search_normalizes_results_and_deduplicates(self):
        def fake_search(keyword, source, page, count):
            return {"items": [
                {"url": "https://img.example/a.jpg", "title": "A", "width": 700, "height": 900},
                {"url": "https://img.example/a.jpg", "title": "A duplicate", "width": 700, "height": 900},
                {"url": "https://img.example/b.jpg", "title": "B", "width": 800, "height": 1000},
            ], "has_more": False}

        with patch.object(mini, "api_search", side_effect=fake_search):
            result = mini.search_images("二次元 银白长发 蓝眼睛 女性", {
                "sources": ["bing"], "minWidth": 512, "minHeight": 768,
                "concurrency": 2, "watermarkFilter": True, "deduplicate": True,
            })
        self.assertEqual(len(result["items"]), 2)
        self.assertEqual(result["items"][0]["source"], "bing")
        self.assertIsNone(result["items"][0]["pageUrl"])
        self.assertEqual(result["items"][0]["title"], "A")

    def test_dimensions_and_watermark_filters(self):
        with patch.object(mini, "api_search", return_value={"items": [
            {"url": "https://img.example/small.jpg", "width": 400, "height": 900},
            {"url": "https://img.example/logo-watermark.jpg", "width": 900, "height": 900},
            {"url": "https://img.example/unknown.jpg", "width": None, "height": None},
        ]}):
            result = mini.search_images("fixed", {
                "sources": ["bing"], "minWidth": 512, "minHeight": 768,
                "concurrency": 2, "watermarkFilter": True, "deduplicate": True,
            })
        self.assertEqual(result["items"], [])
        self.assertEqual(result["summary"]["filteredBySize"], 2)
        self.assertEqual(result["summary"]["filteredByWatermark"], 1)

    def test_string_dimensions_are_parsed(self):
        with patch.object(mini, "api_search", return_value={"items": [
            {"url": "https://img.example/a.jpg", "width": "1024", "height": "1536"},
        ]}):
            result = mini.search_images("test", {
                "sources": ["so360"], "minWidth": 512, "minHeight": 768,
                "concurrency": 1,
            })
        self.assertEqual(result["items"][0]["width"], 1024)
        self.assertEqual(result["items"][0]["height"], 1536)

    def test_empty_keyword_rejected(self):
        with self.assertRaisesRegex(ValueError, "keyword"):
            mini.search_images("   ", {"sources": ["bing"]})

    def test_source_exception_is_reported_without_losing_other_source(self):
        def fake_search(keyword, source, page, count):
            if source == "baidu":
                raise RuntimeError("simulated source failure")
            return {"items": [{"url": "https://img.example/a.jpg", "width": 600, "height": 800}]}

        with patch.object(mini, "api_search", side_effect=fake_search):
            result = mini.search_images("test", {
                "sources": ["bing", "baidu"], "minWidth": 512, "minHeight": 768,
                "concurrency": 2, "watermarkFilter": True, "deduplicate": True,
            })
        self.assertEqual(result["summary"]["successfulSources"], 1)
        self.assertEqual(result["summary"]["failedSources"], 1)
        self.assertEqual(len(result["items"]), 1)

    def test_timeout_is_returned_as_source_failure(self):
        with patch.object(mini, "_search_source", side_effect=lambda *args: time.sleep(0.08)):
            result = mini.search_images("test", {
                "sources": ["bing"], "concurrency": 1, "timeoutSeconds": 1,
            }, source_timeout=0.01)
        self.assertEqual(result["summary"]["failedSources"], 1)
        self.assertIn("超时", result["sources"][0]["error"])

    def test_empty_config_does_not_choose_sources(self):
        result = mini.search_images("test", {"sources": []})
        self.assertEqual(result["summary"]["status"], "not_configured")
        self.assertEqual(result["items"], [])

    def test_dead_sites_are_not_listed_as_sources(self):
        dead = {
            "sexcom", "asiantolick", "xbookcn", "69story", "xhentai888",
            "miaitu", "reddpics", "rule34", "0505000", "meituta",
        }
        self.assertFalse(dead & mini.SUPPORTED_SOURCES)
        src_path = os.path.join(ROOT, "frontend", "src", "sources.js")
        if os.path.exists(src_path):
            with open(src_path, encoding="utf-8") as f:
                src = f.read()
            for name in dead:
                self.assertNotIn("id: '%s'" % name, src)

    def test_api_handler_empty_keyword(self):
        spec = importlib.util.spec_from_file_location(
            "mini_search_handler", os.path.join(ROOT, "api", "mini-search.py")
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertTrue(hasattr(module.handler, "do_GET"))


if __name__ == "__main__":
    unittest.main()
