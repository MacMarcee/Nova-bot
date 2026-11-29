"""Instagram browser link: cookie file for yt-dlp, link parsing, Saved sync into the queue. Offline."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import igbrowser  # noqa: E402
import saved_reels  # noqa: E402

COOKIES = [{"name": "sessionid", "value": "abc", "domain": ".instagram.com", "path": "/", "secure": True,
            "expires": 1900000000}]


class CookieFileTests(unittest.TestCase):
    def test_netscape_file_exists_only_inside_with(self):
        with mock.patch.object(igbrowser.secretstore, "load", return_value={"cookies": COOKIES}):
            with igbrowser.cookie_file() as path:
                text = open(path, encoding="utf-8").read()
            self.assertFalse(os.path.exists(path))  # never left on disk
        self.assertTrue(text.startswith("# Netscape HTTP Cookie File"))
        self.assertIn(".instagram.com\tTRUE\t/\tTRUE\t1900000000\tsessionid\tabc", text)

    def test_no_cookies_when_not_connected(self):
        with mock.patch.object(igbrowser.secretstore, "load", return_value=None):
            with igbrowser.cookie_file() as path:
                self.assertIsNone(path)
            self.assertFalse(igbrowser.status()["connected"])

    def test_link_pattern(self):
        for h, ok in (("/reel/ABC_1/", True), ("/someone/reel/XYZ/", True), ("/p/Q-9/", True),
                      ("/explore/tags/ai/", False), ("/someone/", False)):
            self.assertEqual(bool(igbrowser.LINK_RE.match(h)), ok, h)

    def test_not_connected_runs_nothing(self):
        with mock.patch.object(igbrowser.secretstore, "load", return_value=None):
            with self.assertRaises(ValueError):
                igbrowser.saved_links()


class SyncTests(unittest.TestCase):
    def make(self):
        v = mock.Mock()
        v.watch_video.return_value = "NOT LEARNABLE"
        return saved_reels.SavedReels(v, os.path.join(tempfile.mkdtemp(), "s.json"))

    def test_saved_reels_come_from_instagram_when_connected(self):
        s = self.make()
        with mock.patch.object(igbrowser, "status", return_value={"connected": True, "username": "me"}), \
                mock.patch.object(igbrowser, "saved_links", return_value=[
                    "https://www.instagram.com/reel/A1/", "https://www.instagram.com/p/B2/"]) as sl:
            r = s.learn_saved_reels(count=1)
            self.assertIn("2 posts, 2 new", r)
            self.assertEqual(s.status()["waiting"], 1)
            s.learn_saved_reels(count=1)  # queue not empty + synced recently: no second browser run
            self.assertEqual(sl.call_count, 1)

    def test_instagram_error_does_not_break_queue(self):
        s = self.make()
        with mock.patch.object(igbrowser, "status", return_value={"connected": True}), \
                mock.patch.object(igbrowser, "saved_links", side_effect=ValueError("logged out")):
            r = s.learn_saved_reels(links="https://www.instagram.com/reel/Z9/")
        self.assertIn("Couldn't read your Saved reels", r)
        self.assertIn("Watched 1", r)


if __name__ == "__main__":
    unittest.main()
