import unittest

from termux_grok.mail import extract_code
from termux_grok.triage import clean_body, mask_digits, build_prompt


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
