"""Learning from the user's own saved Instagram reels (export parsing + queue). Offline."""
import json
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import saved_reels  # noqa: E402

# Shape of your_instagram_activity/saved/saved_posts.json in Instagram's data export.
EXPORT = {"saved_saved_media": [
    {"title": "ai_guy", "string_map_data": {"Saved on": {
        "href": "https://www.instagram.com/reel/AAA111/", "timestamp": 1730000000}}},
    {"title": "gym_guy", "string_map_data": {"Saved on": {
        "href": "https://www.instagram.com/gym_guy/reel/BBB222/?igsh=xyz", "timestamp": 1730000001}}},
    {"title": "dead", "string_map_data": {"Saved on": {
        "href": "https://www.instagram.com/p/CCC333/", "timestamp": 1730000002}}},
]}


class FakeVideo:
    def __init__(self):
        self.watched = []

    def watch_video(self, url):
        self.watched.append(url)
        if "AAA111" in url:
            return "=== Content of the video ===\nVIDEO " + url + "\nSpeech: give the model an example\n=== end ==="
        if "BBB222" in url:
            return "=== Content ===\n...\nNOT LEARNABLE: this video is not about improving an AI"
        return "ERROR: Instagram didn't let me open it"


class SavedReelsTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.zip = os.path.join(self.dir, "instagram-me-2026.zip")
        with zipfile.ZipFile(self.zip, "w") as z:
            z.writestr("your_instagram_activity/saved/saved_posts.json", json.dumps(EXPORT).replace("/", r"\/"))  # IG escapes /
            z.writestr("your_instagram_activity/likes/liked_posts.json",
                       json.dumps({"x": "https://www.instagram.com/reel/LIKED9/"}))
        self.video = FakeVideo()
        self.s = saved_reels.SavedReels(self.video, os.path.join(self.dir, "state.json"))

    def test_links_are_found_and_normalized(self):
        links = saved_reels.links_in(json.dumps(EXPORT).replace("/", r"\/"))
        self.assertEqual(links, ["https://www.instagram.com/reel/AAA111/", "https://www.instagram.com/reel/BBB222/",
                                 "https://www.instagram.com/p/CCC333/"])

    def test_zip_import_reads_only_saved_files(self):
        found, new = self.s.add(self.zip)
        self.assertEqual((found, new), (3, 3))
        self.assertEqual(self.s.status()["waiting"], 3)  # the liked reel is not imported
        self.assertEqual(self.s.add(self.zip), (3, 0))  # importing again adds nothing

    def test_learning_run_sorts_ai_offtopic_and_failed(self):
        r = self.s.learn_saved_reels(path=self.zip, count=5)
        self.assertIn("1 about AI", r)
        self.assertIn("1 not about AI", r)
        self.assertIn("1 couldn't be opened", r)
        self.assertIn("give the model an example", r)  # AI reel content is handed over for add_rule
        self.assertNotIn("NOT LEARNABLE", r)  # off-topic content is not
        self.assertEqual(self.s.status(), {"waiting": 0, "ai": 1, "off": 1, "failed": 1})
        self.assertIn("No saved reels are waiting", self.s.learn_saved_reels())
        self.assertEqual(len(self.video.watched), 3)  # nothing is watched twice

    def test_queue_continues_in_batches(self):
        r = self.s.learn_saved_reels(path=self.zip, count=1)
        self.assertIn("2 still waiting", r)
        self.s.learn_saved_reels(count=1)
        self.assertEqual(self.s.status()["waiting"], 1)

    def test_pasted_links_and_bad_input(self):
        r = self.s.learn_saved_reels(links="look https://www.instagram.com/reels/AAA111 thanks", count=1)
        self.assertIn("1 about AI", r)
        self.assertTrue(self.s.learn_saved_reels(path=os.path.join(self.dir, "nope.zip")).startswith("ERROR"))
        empty = os.path.join(self.dir, "e.json")
        with open(empty, "w") as f:
            f.write("{}")
        self.assertIn("no reel links", self.s.learn_saved_reels(path=empty))


if __name__ == "__main__":
    unittest.main()
