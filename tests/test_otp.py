import unittest
from datetime import datetime, timedelta, timezone

import os
import time

# These tests compare clock strings in the user's device zone (Asia/Tokyo), so pin it
# regardless of the machine's timezone (GitHub runners are UTC).
os.environ["TZ"] = "Asia/Tokyo"
time.tzset()


from termux_grok.mail import extract_code
from termux_grok.otp import format_hms, format_local_time, format_timing_report, mail_age_seconds
from termux_grok.mail import parse_internaldate
from termux_grok.triage import clean_body, mask_digits, build_prompt


class Timing(unittest.TestCase):
    def test_format_local_time(self):
        dt = datetime(2026, 12, 6, 5, 55, 12, 345000)
        self.assertEqual(format_local_time(dt.timestamp()), "05:55:12.345")

    def test_format_local_time_midnight_padding(self):
        dt = datetime(2026, 12, 6, 0, 5, 6, 7000)
        self.assertEqual(format_local_time(dt.timestamp()), "00:05:06.007")

    def test_mail_age_seconds(self):
        received = datetime(2026, 12, 6, 5, 55, 12, 345000, tzinfo=timezone(timedelta(hours=9)))
        header = "Sun, 06 Dec 2026 05:55:07 +0900"
        delay = mail_age_seconds(header, received.timestamp())
        self.assertIsNotNone(delay)
        self.assertAlmostEqual(delay, 5.345, places=3)

    def test_mail_age_unparseable(self):
        self.assertIsNone(mail_age_seconds("", 0))
        self.assertIsNone(mail_age_seconds("not-a-date", 0))

    def test_timing_report_copy(self):
        started = datetime(2026, 12, 6, 5, 55, 4, 135000).timestamp()
        received = datetime(2026, 12, 6, 5, 55, 12, 345000).timestamp()
        finished = datetime(2026, 12, 6, 5, 55, 12, 465000).timestamp()
        arrived = datetime(2026, 12, 6, 5, 55, 11, tzinfo=timezone(timedelta(hours=9))).timestamp()
        lines = format_timing_report(
            started_at=started,
            received_at=received,
            finished_at=finished,
            copy_s=0.12,
            mail_date="Sun, 06 Dec 2026 05:55:07 +0900",
            internaldate=arrived,
        )
        self.assertEqual(lines[0], "received 05:55:12.345 (waited 8.21s)")
        self.assertEqual(
            lines[1],
            "mail 05:55:07 → gmail 05:55:11 (+4s delivery) → received 05:55:12.345 (+1.3s detect)",
        )
        self.assertEqual(lines[2], "copied in 0.12s")
        self.assertEqual(lines[3], "total 8.33s")
        joined = "\n".join(lines)
        self.assertNotIn("@", joined)
        self.assertNotIn("gmail.com", joined.lower())

    def test_timing_breakdown_matches_example_shape(self):
        tz = timezone(timedelta(hours=9))
        composed = datetime(2026, 12, 6, 7, 1, 2, tzinfo=tz)
        arrived = datetime(2026, 12, 6, 7, 1, 15, tzinfo=tz)
        received = datetime(2026, 12, 6, 7, 1, 16, 200000, tzinfo=tz)
        lines = format_timing_report(
            started_at=composed.timestamp(),
            received_at=received.timestamp(),
            finished_at=received.timestamp() + 0.5,
            mail_date="Sun, 06 Dec 2026 07:01:02 +0900",
            internaldate=arrived.timestamp(),
        )
        self.assertEqual(
            lines[1],
            "mail 07:01:02 → gmail 07:01:15 (+13s delivery) → received 07:01:16.200 (+1.2s detect)",
        )
        self.assertNotIn("@", "\n".join(lines))

    def test_timing_breakdown_includes_detected_via(self):
        tz = timezone(timedelta(hours=9))
        composed = datetime(2026, 12, 6, 7, 1, 2, tzinfo=tz)
        arrived = datetime(2026, 12, 6, 7, 1, 15, tzinfo=tz)
        received = datetime(2026, 12, 6, 7, 1, 16, 200000, tzinfo=tz)
        lines = format_timing_report(
            started_at=composed.timestamp(),
            received_at=received.timestamp(),
            finished_at=received.timestamp() + 0.5,
            mail_date="Sun, 06 Dec 2026 07:01:02 +0900",
            internaldate=arrived.timestamp(),
            detected_via="poll",
        )
        self.assertIn("(+1.2s detect via poll)", lines[1])
        self.assertNotIn("@", "\n".join(lines))
        lines_idle = format_timing_report(
            started_at=composed.timestamp(),
            received_at=received.timestamp(),
            finished_at=received.timestamp() + 0.5,
            mail_date="Sun, 06 Dec 2026 07:01:02 +0900",
            internaldate=arrived.timestamp(),
            detected_via="idle",
        )
        self.assertIn("(+1.2s detect via idle)", lines_idle[1])

    def test_internaldate_utc_converted_to_local(self):
        # 22:01:15 +0000 is 07:01:15 the next day in Asia/Tokyo (the device zone).
        ts = parse_internaldate('INTERNALDATE "06-Dec-2026 22:01:15 +0000"')
        self.assertIsNotNone(ts)
        self.assertEqual(format_hms(ts), "07:01:15")
        self.assertEqual(
            datetime.fromtimestamp(ts).strftime("%Y-%m-%d"),
            "2026-12-07",
        )

    def test_parse_internaldate_space_padded_day(self):
        ts = parse_internaldate(b'INTERNALDATE " 6-Dec-2026 07:01:15 +0900"')
        self.assertEqual(format_hms(ts), "07:01:15")

    def test_timing_report_typed_only(self):
        started = 1000.0
        lines = format_timing_report(
            started_at=started,
            received_at=started + 8.21,
            finished_at=started + 8.66,
            type_s=0.45,
        )
        self.assertEqual(lines[0], f"received {format_local_time(started + 8.21)} (waited 8.21s)")
        self.assertEqual(lines[1], "typed in 0.45s")
        self.assertEqual(lines[2], "total 8.66s")
        self.assertTrue(all(not l.startswith("mail ") for l in lines))
        self.assertTrue(all(not l.startswith("copied ") for l in lines))




class ExtractCode(unittest.TestCase):
    def test_japanese_keyword(self):
        self.assertEqual(extract_code("", "認証コード：123456 をご入力ください"), "123456")

    def test_english_keyword(self):
        self.assertEqual(extract_code("", "Your verification code is 8842"), "8842")

    def test_subject_fallback(self):
        self.assertEqual(extract_code("[Service] 654321", "hello"), "654321")

    def test_none(self):
        self.assertIsNone(extract_code("Weekly newsletter", "Sale on Monday"))

    def test_not_part_of_longer_number(self):
        self.assertIsNone(extract_code("", "code 123456789012"))


class Masking(unittest.TestCase):
    def test_mask(self):
        self.assertEqual(mask_digits("code 123456, qty 2, tel 0312345678"), "code ####, qty 2, tel ####")

    def test_prompt_never_contains_code(self):
        p = build_prompt([("a@example.com", "Your code 998877", "認証コード：123456 https://x.example/t?id=1")])
        self.assertNotIn("998877", p)
        self.assertNotIn("123456", p)
        self.assertIn("<url>", p)

    def test_body_truncated(self):
        self.assertLessEqual(len(clean_body("a" * 5000)), 600)


if __name__ == "__main__":
    unittest.main()
