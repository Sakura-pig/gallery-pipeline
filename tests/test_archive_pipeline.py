# -*- coding: utf-8 -*-
import csv
import base64
import tempfile
import unittest
import zipfile
from pathlib import Path

from eh_pipeline.organizer.archive_pipeline import (
    approved_rows, extract_approved, is_approved, pack_extracted,
    read_review_csv, rename_approved, review_counts, scan_archives,
    validate_approved, write_review_csv,
)
from eh_pipeline.organizer.archive_index import ArchiveIndex
from eh_pipeline.organizer.archive_names import parse_archive_name


class FakeSeven:
    def extract(self, source, dest):
        dest = Path(dest)
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "page.txt").write_text("x", encoding="utf-8")
        return dest


class FakeImageSeven:
    def extract(self, source, dest):
        dest = Path(dest)
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "001.png").write_bytes(base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII="
        ))
        return dest


class ArchivePipelineTests(unittest.TestCase):
    def test_scan_and_review_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "in"
            root.mkdir()
            (root / "[Circle] Title [DL版].zip").write_bytes(b"x")
            (root / "[CircleA (A1)、CircleB (A2)] Title.zip").write_bytes(b"x")
            (root / "No Bracket.zip").write_bytes(b"x")
            (root / "x.zip.bt.xltd").write_bytes(b"x")
            (root / "x.mp4").write_bytes(b"x")
            result = scan_archives(root)
            self.assertEqual(len(result.items), 3)
            self.assertEqual(result.auto, 1)
            self.assertEqual(result.review, 2)
            self.assertEqual(result.ignored, 1)

            csv_path = Path(tmp) / "review.csv"
            write_review_csv(result, csv_path)
            rows = read_review_csv(csv_path)
            self.assertEqual(len(rows), 3)
            self.assertEqual(approved_rows(rows), [])
            self.assertEqual(validate_approved(rows, root), [])

            rows[0]["approved"] = "1"
            rows[0]["final_name"] = "Final"
            work = Path(tmp) / "work"
            out = extract_approved(rows, root, work, FakeSeven())
            self.assertEqual(len(out), 1)
            self.assertEqual(out[0].status, "EXTRACTED")
            self.assertTrue((work / out[0].destination.name / "page.txt").is_file())

    def test_validation_blocks_bad_path_and_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "in"
            root.mkdir()
            good = root / "[Circle] A.zip"
            good.write_bytes(b"x")
            rows = [
                {"path": str(good), "approved": "1", "final_name": "Same"},
                {"path": str(good), "approved": "1", "final_name": "Same"},
            ]
            errors = validate_approved(rows, root)
            self.assertTrue(any("duplicate final_name" in e for e in errors))

            rows[0]["path"] = str(Path(tmp) / "outside.zip")
            errors = validate_approved(rows, root)
            self.assertTrue(any("outside input" in e for e in errors))

    def test_read_review_rejects_missing_columns(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad.csv"
            p.write_text("path,approved\nx.zip,1\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                read_review_csv(p)

    def test_counts(self):
        rows = [
            {"status": "AUTO", "approved": ""},
            {"status": "REVIEW", "approved": "1"},
            {"status": "UNPARSED", "approved": ""},
        ]
        self.assertEqual(
            review_counts(rows),
            {"total": 3, "approved": 1, "auto": 1, "review": 1, "unparsed": 1},
        )
        self.assertTrue(is_approved("TRUE"))
        self.assertTrue(is_approved(" yes "))

    def test_index_flags_author_multiple_circles(self):
        index = ArchiveIndex()
        index.add(parse_archive_name("[CircleA (Author)] A.zip"))
        index.add(parse_archive_name("[CircleB (Author)] B.zip"))
        self.assertEqual(
            index.ambiguity(parse_archive_name("[CircleC (Author)] C.zip")),
            ["artist_multiple_circles"],
        )
        self.assertEqual(
            index.ambiguity(parse_archive_name("[Author] D.zip")),
            ["single_author_has_circle"],
        )

    def test_rename_approved_is_gated_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "in"
            root.mkdir()
            src = root / "[Circle] Old [DL版].zip"
            src.write_bytes(b"x")
            rows = [{
                "path": str(src), "approved": "1",
                "final_name": "[Circle] New",
            }]
            results = rename_approved(rows, root, dry_run=True)
            self.assertEqual(results[0].status, "WOULD_RENAME")
            self.assertTrue(src.exists())

            results = rename_approved(rows, root)
            self.assertEqual(results[0].status, "RENAMED")
            self.assertEqual(results[0].target.name, "[Circle] New.zip")
            self.assertTrue(results[0].target.exists())
            self.assertFalse(src.exists())

    def test_rename_preserves_dots_in_title(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "in"
            root.mkdir()
            src = root / "Old.zip"
            src.write_bytes(b"x")
            rows = [{"path": str(src), "approved": "1", "final_name": "Vol.1"}]
            results = rename_approved(rows, root)
            self.assertEqual(results[0].status, "RENAMED")
            self.assertEqual(results[0].target.name, "Vol.1.zip")

    def test_rename_blocks_colliding_sanitized_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "in"
            root.mkdir()
            a = root / "a.zip"
            b = root / "b.zip"
            a.write_bytes(b"x")
            b.write_bytes(b"y")
            rows = [
                {"path": str(a), "approved": "1", "final_name": "Name"},
                {"path": str(b), "approved": "1", "final_name": "Name.zip"},
            ]
            with self.assertRaises(ValueError):
                rename_approved(rows, root)

    def test_extract_then_pack(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "in"
            root.mkdir()
            src = root / "[Circle] Title.zip"
            src.write_bytes(b"x")
            rows = [{"path": str(src), "approved": "1", "final_name": "Vol.1"}]
            work = Path(tmp) / "work"
            out = Path(tmp) / "out"
            extracted = extract_approved(rows, root, work, FakeImageSeven())
            self.assertEqual(extracted[0].status, "EXTRACTED")
            self.assertTrue(rows[0]["extracted_dir"])
            packed = pack_extracted(rows, out)
            self.assertEqual(packed[0].status, "PACKED")
            self.assertEqual(packed[0].pages, 1)
            self.assertEqual(packed[0].output.name, "Vol.1.zip")
            self.assertTrue(packed[0].output.is_file())

    def test_pack_preserves_manual_names_and_nested_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            (src / "sub").mkdir(parents=True)
            (src / "custom name.png").write_bytes(b"x")
            (src / "sub" / "001.jpg").write_bytes(b"y")
            rows = [{
                "path": str(Path(tmp) / "a.zip"), "approved": "1",
                "final_name": "Book", "extracted_dir": str(src),
            }]
            out = Path(tmp) / "out"
            result = pack_extracted(rows, out)
            self.assertEqual(result[0].status, "PACKED")
            with zipfile.ZipFile(result[0].output) as z:
                self.assertEqual(set(z.namelist()), {"custom name.png", "sub/001.jpg"})

    def test_pack_requires_extract_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "in"
            root.mkdir()
            src = root / "a.zip"
            src.write_bytes(b"x")
            rows = [{"path": str(src), "approved": "1", "final_name": "a"}]
            out = Path(tmp) / "out"
            missing = pack_extracted(rows, out)
            self.assertEqual(missing[0].status, "ERROR")
            self.assertIn("not extracted", missing[0].error)

            extracted = Path(tmp) / "extracted"
            extracted.mkdir()
            (extracted / "001.png").write_bytes(base64.b64decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII="
            ))
            rows[0]["extracted_dir"] = str(extracted)
            first = pack_extracted(rows, out)
            self.assertEqual(first[0].status, "PACKED")
            second = pack_extracted(rows, out)
            self.assertEqual(second[0].status, "ERROR")
            self.assertIn("exists", second[0].error)

    def test_extract_does_not_delete_existing_work_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "in"
            root.mkdir()
            src = root / "a.zip"
            src.write_bytes(b"x")
            work = Path(tmp) / "work"
            work.mkdir()
            # Simulate an older extracted directory with the same source hash.
            import hashlib
            digest = hashlib.sha1(str(src.resolve()).encode("utf-8")).hexdigest()[:10]
            old = work / f"a-{digest}"
            old.mkdir()
            (old / "keep.txt").write_text("keep", encoding="utf-8")
            rows = [{"path": str(src), "approved": "1", "final_name": "a"}]
            out = extract_approved(rows, root, work, FakeSeven())
            self.assertEqual(out[0].status, "EXTRACTED")
            self.assertNotEqual(out[0].destination, old)
            self.assertTrue((old / "keep.txt").is_file())

    def test_rename_blocks_existing_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "in"
            root.mkdir()
            src = root / "a.zip"
            target = root / "b.zip"
            src.write_bytes(b"x")
            target.write_bytes(b"y")
            rows = [{"path": str(src), "approved": "1", "final_name": "b"}]
            results = rename_approved(rows, root)
            self.assertEqual(results[0].status, "ERROR")
            self.assertIn("exists", results[0].error)


if __name__ == "__main__":
    unittest.main()
