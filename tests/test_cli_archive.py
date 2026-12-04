# -*- coding: utf-8 -*-
import unittest

from eh_pipeline.cli import build_parser


class ArchiveParserTests(unittest.TestCase):
    def test_nontorrent_args(self):
        args = build_parser().parse_args(
            ["nontorrent", "--gid", "123", "--method", "gp", "--range", "1-5"]
        )
        self.assertEqual(args.command, "nontorrent")
        self.assertEqual(args.gid, 123)
        self.assertEqual(args.method, "gp")
        self.assertEqual(args.range, "1-5")

    def test_archive_scan_args(self):
        args = build_parser().parse_args(
            ["archive", "scan", "--input", "inbox"]
        )
        self.assertEqual(args.command, "archive")
        self.assertEqual(args.archive_action, "scan")
        self.assertEqual(args.input, "inbox")

    def test_archive_extract_args(self):
        args = build_parser().parse_args(
            ["archive", "extract", "--status", "AUTO", "--pack", "--limit", "2"]
        )
        self.assertEqual(args.archive_action, "extract")
        self.assertEqual(args.status, "AUTO")
        self.assertTrue(args.pack)
        self.assertEqual(args.limit, 2)

    def test_archive_rename_args(self):
        args = build_parser().parse_args(
            ["archive", "rename", "--status", "ALL", "--dry-run"]
        )
        self.assertEqual(args.archive_action, "rename")
        self.assertTrue(args.dry_run)
        self.assertEqual(args.status, "ALL")

    def test_archive_limit_must_be_positive(self):
        with self.assertRaises(SystemExit):
            build_parser().parse_args(
                ["archive", "rename", "--status", "REVIEW", "--limit", "0"]
            )


if __name__ == "__main__":
    unittest.main()
