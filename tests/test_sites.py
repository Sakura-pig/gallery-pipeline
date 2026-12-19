# -*- coding: utf-8 -*-
import tempfile
import unittest
from pathlib import Path

from eh_pipeline.config import Config
from eh_pipeline.sites import (
    SITES, enabled_sites, gallery_dl_sites, load_sites,
)


class SitesTests(unittest.TestCase):
    def _cfg(self, sites=None):
        raw = {"sites": sites or {}}
        return Config(raw, Path(tempfile.gettempdir()))

    def test_registry_defaults_disabled(self):
        specs = load_sites(self._cfg())
        self.assertEqual(set(specs), set(SITES))
        self.assertFalse(any(s.enabled for s in specs.values()))

    def test_enable_and_override(self):
        cfg = self._cfg({
            "nhentai": {"enabled": True, "rate_limit_rps": 3.0,
                        "options": {"api_key": "k"}},
            "hitomi": {"enabled": True},
        })
        specs = load_sites(cfg)
        self.assertTrue(specs["nhentai"].enabled)
        self.assertEqual(specs["nhentai"].rate_limit_rps, 3.0)
        self.assertEqual(specs["nhentai"].options["api_key"], "k")
        self.assertEqual([s.key for s in enabled_sites(cfg)], ["nhentai", "hitomi"])
        self.assertEqual([s.key for s in gallery_dl_sites(cfg)], ["nhentai", "hitomi"])

    def test_url_templates(self):
        specs = load_sites(self._cfg())
        self.assertEqual(specs["nhentai"].url_for(123), "https://nhentai.net/g/123/")
        self.assertIn("query=foo", specs["nhentai"].search_for("foo", 2))
        self.assertEqual(
            specs["wnacg"].url_for(456),
            "https://www.wnacg.com/photos-index-aid-456.html",
        )

    def test_unknown_override_ignored(self):
        specs = load_sites(self._cfg({"nosuchsite": {"enabled": True}}))
        self.assertNotIn("nosuchsite", specs)

    def test_backends_cover_targets(self):
        self.assertEqual(SITES["18comic"].backend, "jmcomic")
        self.assertEqual(SITES["chaika"].backend, "metadata")
        self.assertEqual(SITES["wnacg"].backend, "html")


if __name__ == "__main__":
    unittest.main()
