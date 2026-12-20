import unittest

from rex.browser_guard.url_guard import (
    UrlGuardError,
    validate_resolved_addresses,
    validate_url,
)


class ValidateUrlTests(unittest.TestCase):
    def ok(self, url):
        return validate_url(url)

    def bad(self, url, code):
        with self.assertRaises(UrlGuardError) as ctx:
            validate_url(url)
        self.assertEqual(str(ctx.exception), code)

    def test_public_https(self):
        r = self.ok("https://example.com/path?q=1")
        self.assertEqual(r["host"], "example.com")
        self.assertIsNone(r["port"])

    def test_public_ip_literal(self):
        self.assertEqual(self.ok("https://8.8.8.8/")["host"], "8.8.8.8")

    def test_idna_host(self):
        r = self.ok("https://مثال.com/")
        self.assertTrue(r["host"].startswith("xn--"))

    def test_scheme_blocked(self):
        for u in ("file:///etc/passwd", "ftp://example.com/", "javascript:alert(1)"):
            self.bad(u, "bad_scheme")

    def test_credentials_blocked(self):
        self.bad("https://user:pass@example.com/", "credentials_in_url")

    def test_nonstandard_port_blocked(self):
        self.bad("https://example.com:8443/", "nonstandard_port")
        self.bad("http://example.com:443/", "nonstandard_port")

    def test_private_and_metadata_blocked(self):
        for u in ("http://127.0.0.1/", "http://10.0.0.5/", "http://192.168.1.1/",
                  "http://169.254.169.254/latest/meta-data/", "http://[::1]/",
                  "http://[::ffff:127.0.0.1]/", "http://100.64.0.1/",
                  "http://192.0.2.1/", "http://0.0.0.0/"):
            self.bad(u, "non_public_address")

    def test_ipv6_transition_embedding_blocked(self):
        # NAT64/compatible forms embedding private/metadata IPv4 report
        # is_global in ipaddress; the guard must reject the prefixes.
        for u in ("http://[64:ff9b::a9fe:a9fe]/latest/meta-data/",
                  "http://[64:ff9b::7f00:1]/", "http://[64:ff9b::808:808]/",
                  "http://[64:ff9b:1::7f00:1]/", "http://[::127.0.0.1]/",
                  "http://[2002:7f00:1::1]/",
                  "http://[2001:0:4136:e378:8000:63bf:3fff:fdd2]/"):
            self.bad(u, "non_public_address")

    def test_hex_word_hostname_not_ambiguous(self):
        self.assertEqual(self.ok("https://dead.beef/")["host"], "dead.beef")

    def test_ambiguous_numeric_hosts_blocked(self):
        for u in ("http://2130706433/", "http://0x7f000001/", "http://0177.0.0.1/"):
            self.bad(u, "ambiguous_host")

    def test_local_names_blocked(self):
        for u in ("http://localhost/", "http://printer.local/", "http://svc.internal/"):
            self.bad(u, "non_public_host")

    def test_fragment_and_garbage_blocked(self):
        self.bad("https://example.com/#frag", "fragment_not_allowed")
        self.bad("", "bad_url")
        self.bad("https://exa mple.com/", "bad_url")
        self.bad("https:\\\\example.com/", "bad_url")
        self.bad("https://example.com/\x7f", "bad_url")


class ResolvedAddressTests(unittest.TestCase):
    def test_all_public(self):
        self.assertEqual(validate_resolved_addresses(["8.8.8.8", "1.1.1.1"]),
                         ["8.8.8.8", "1.1.1.1"])

    def test_one_private_rejects_all(self):
        with self.assertRaises(UrlGuardError):
            validate_resolved_addresses(["8.8.8.8", "10.0.0.1"])

    def test_mapped_ipv6_private_rejected(self):
        with self.assertRaises(UrlGuardError):
            validate_resolved_addresses(["::ffff:169.254.169.254"])

    def test_transition_embedding_rejected(self):
        for addr in ("64:ff9b::a9fe:a9fe", "::127.0.0.1", "2002:7f00:1::1"):
            with self.assertRaises(UrlGuardError):
                validate_resolved_addresses(["8.8.8.8", addr])

    def test_empty_rejected(self):
        with self.assertRaises(UrlGuardError):
            validate_resolved_addresses([])


if __name__ == "__main__":
    unittest.main()
