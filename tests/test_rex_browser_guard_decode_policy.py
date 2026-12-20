import unittest

from rex.browser_guard.decode_policy import DecodePolicyError, decode_body


class DecodeBodyTests(unittest.TestCase):
    def test_utf8_arabic_html(self):
        body = "<html><body>مرحبا بالعالم</body></html>".encode()
        result = decode_body(body, media_type="text/html", charset="utf-8")
        self.assertIn("مرحبا", result["text"])
        self.assertFalse(result["truncated"])

    def test_utf8_bom_stripped_only_for_utf8(self):
        body = b"\xef\xbb\xbfhello"
        self.assertEqual(
            decode_body(body, media_type="text/plain", charset="utf-8")["text"],
            "hello",
        )
        with self.assertRaises(DecodePolicyError):
            decode_body(body, media_type="text/plain", charset="windows-1256")

    def test_windows_1256_arabic(self):
        body = "سلام".encode("windows-1256")
        result = decode_body(body, media_type="text/plain", charset="windows-1256")
        self.assertEqual(result["text"], "سلام")

    def test_binary_magic_and_nul_rejected(self):
        for body in (b"%PDF-1.7 x", b"PK\x03\x04x", b"a\x00b", b"\xff\xfeh\x00"):
            with self.assertRaises(DecodePolicyError):
                decode_body(body, media_type="text/html", charset="utf-8")

    def test_meta_charset_conflict_rejected(self):
        body = b'<meta charset="windows-1256"><p>hi</p>'
        with self.assertRaises(DecodePolicyError):
            decode_body(body, media_type="text/html", charset="utf-8")
        ok = b'<meta charset="utf-8"><p>hi</p>'
        self.assertIn("hi", decode_body(ok, media_type="text/html", charset="utf-8")["text"])

    def test_strict_decode_and_allowlist(self):
        with self.assertRaises(DecodePolicyError):
            decode_body(b"\xff\xff", media_type="text/plain", charset="utf-8")
        with self.assertRaises(DecodePolicyError):
            decode_body(b"hi", media_type="application/pdf", charset="utf-8")
        with self.assertRaises(DecodePolicyError):
            decode_body(b"hi", media_type="text/plain", charset="utf-16")

    def test_control_chars_and_truncation(self):
        with self.assertRaises(DecodePolicyError):
            decode_body(b"a\x01b", media_type="text/plain", charset="utf-8")
        result = decode_body(b"a" * 200_001, media_type="text/plain", charset="utf-8")
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["text"]), 200_000)


if __name__ == "__main__":
    unittest.main()
