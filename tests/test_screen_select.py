import os
import tempfile
import unittest
from datetime import datetime

from termux_grok.cli import find_latest_screenshot, format_screenshot_age, SCREENSHOT_STALE_AFTER


class LatestScreenshot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.d1 = os.path.join(self.root, "Pictures", "Screenshots")
        self.d2 = os.path.join(self.root, "DCIM", "Screenshots")
        os.makedirs(self.d1)
        os.makedirs(self.d2)

    def tearDown(self):
        self.tmp.cleanup()

    def touch(self, directory, name, mtime, content=b"png"):
        path = os.path.join(directory, name)
        with open(path, "wb") as f:
            f.write(content)
        os.utime(path, (mtime, mtime))
        return path

    def test_newest_wins_across_dirs(self):
        self.touch(self.d1, "old.png", 1_000)
        newer = self.touch(self.d2, "new.png", 2_000)
        self.assertEqual(find_latest_screenshot([self.d1, self.d2]), newer)

    def test_same_dir_newest_wins(self):
        self.touch(self.d1, "a.png", 1_000)
        newer = self.touch(self.d1, "b.png", 1_500)
        self.touch(self.d1, "c.png", 1_200)
        self.assertEqual(find_latest_screenshot([self.d1]), newer)

    def test_case_insensitive_png(self):
        path = self.touch(self.d1, "Shot.PNG", 3_000)
        self.assertEqual(find_latest_screenshot([self.d1]), path)

    def test_ignores_non_png(self):
        self.touch(self.d1, "photo.jpg", 9_000)
        self.touch(self.d1, "notes.txt", 9_000)
        self.touch(self.d1, "also.PNG.bak", 9_000)
        kept = self.touch(self.d1, "ok.png", 1_000)
        self.assertEqual(find_latest_screenshot([self.d1]), kept)

    def test_missing_dirs_ignored(self):
        missing = os.path.join(self.root, "nope")
        kept = self.touch(self.d1, "ok.png", 1_000)
        self.assertEqual(find_latest_screenshot([missing, self.d1]), kept)

    def test_all_missing_or_empty_returns_none(self):
        missing = os.path.join(self.root, "nope")
        empty = os.path.join(self.root, "empty")
        os.makedirs(empty)
        self.assertIsNone(find_latest_screenshot([missing]))
        self.assertIsNone(find_latest_screenshot([empty]))
        self.assertIsNone(find_latest_screenshot([]))

    def test_ignores_directory_named_png(self):
        os.makedirs(os.path.join(self.d1, "notfile.png"))
        kept = self.touch(self.d1, "real.png", 1)
        self.assertEqual(find_latest_screenshot([self.d1]), kept)


class ScreenshotAge(unittest.TestCase):
    def test_minutes_and_clock(self):
        taken = datetime(2026, 12, 6, 6, 35, 12)
        mtime = taken.timestamp()
        self.assertEqual(
            format_screenshot_age(mtime, mtime + 3 * 60),
            "taken 3 min ago, 06:35:12",
        )

    def test_seconds(self):
        taken = datetime(2026, 12, 6, 6, 35, 12)
        mtime = taken.timestamp()
        self.assertEqual(format_screenshot_age(mtime, mtime + 45), "taken 45 sec ago, 06:35:12")
        self.assertEqual(format_screenshot_age(mtime, mtime + 59.9), "taken 59 sec ago, 06:35:12")
        self.assertEqual(format_screenshot_age(mtime, mtime + 60), "taken 1 min ago, 06:35:12")

    def test_hours_and_days(self):
        taken = datetime(2026, 12, 6, 6, 35, 12)
        mtime = taken.timestamp()
        self.assertEqual(format_screenshot_age(mtime, mtime + 3600), "taken 1 hr ago, 06:35:12")
        self.assertEqual(
            format_screenshot_age(mtime, mtime + 86400),
            "taken 1 day ago, 2026-12-06 06:35:12",
        )
        self.assertEqual(
            format_screenshot_age(mtime, mtime + 2 * 86400),
            "taken 2 days ago, 2026-12-06 06:35:12",
        )

    def test_stale_threshold_is_ten_minutes(self):
        self.assertEqual(SCREENSHOT_STALE_AFTER, 10 * 60)

    def test_future_mtime_is_zero_seconds(self):
        taken = datetime(2026, 12, 6, 6, 35, 12)
        mtime = taken.timestamp()
        self.assertEqual(format_screenshot_age(mtime, mtime - 10), "taken 0 sec ago, 06:35:12")


if __name__ == "__main__":
    unittest.main()
