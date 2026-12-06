# -*- coding: utf-8 -*-
import tempfile
import unittest
from pathlib import Path

from eh_pipeline.db import Database


class DatabasePrefTests(unittest.TestCase):
    def test_duplicate_tag_pref_does_not_delete_existing(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "db.sqlite")
            try:
                db.replace_tag_prefs([
                    {"tag": "a", "weight": 1},
                    {"tag": "b", "weight": 2},
                ])
                with self.assertRaises(ValueError):
                    db.replace_tag_prefs([
                        {"tag": "a", "weight": 3},
                        {"tag": "a", "weight": 4},
                    ])
                rows = [(r["tag"], r["weight"]) for r in db.list_tag_prefs()]
                self.assertEqual(rows, [("a", 1), ("b", 2)])
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
