# -*- coding: utf-8 -*-
import unittest

from eh_pipeline.download.thunder import ThunderClient


class ThunderTests(unittest.TestCase):
    def test_command(self):
        c = ThunderClient("Thunder.exe", "downloads/thunder")
        cmd = c.command_for_magnet("magnet:?xt=urn:btih:abc")
        self.assertEqual(cmd[0], "Thunder.exe")
        self.assertEqual(cmd[1], "magnet:?xt=urn:btih:abc")
        self.assertEqual(cmd[2], "-StartType:magnet")


if __name__ == "__main__":
    unittest.main()
