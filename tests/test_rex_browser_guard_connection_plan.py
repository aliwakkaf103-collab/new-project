"""Synthetic tests for the pinned connection plan (no network)."""
import unittest

from rex.browser_guard.connection_plan import (
    ConnectionPlanError,
    assert_peer,
    build_plan,
)

NOW = 1000.0


def plan(url="https://example.com/a?x=1", addresses=None, ttl=60):
    if addresses is None:
        addresses = ["93.184.216.34"]
    return build_plan(url, addresses, ttl_seconds=ttl, now=NOW)


class ConnectionPlanTests(unittest.TestCase):
    def test_plan_pins_addresses_and_preserves_target_internally(self):
        p = plan(addresses=[
            "93.184.216.34", "93.184.216.34",
            "2606:2800:220:1:248:1893:25c8:1946",
        ])
        self.assertEqual(
            p.addresses,
            ("93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946"),
        )
        self.assertEqual(p.request_target, "/a?x=1")
        self.assertNotIn("x=1", repr(p))
        self.assertNotIn("/a", repr(p))

    def test_headers_are_fixed_allowlist_without_secrets(self):
        headers = plan().request_headers()
        self.assertEqual(headers["Host"], "example.com")
        self.assertEqual(headers["Accept-Encoding"], "identity")
        self.assertFalse({"Cookie", "Authorization", "Referer"} & headers.keys())

    def test_tls_hostname_is_original_host_not_pinned_ip(self):
        self.assertEqual(plan().tls_server_hostname, "example.com")
        self.assertIsNone(plan("http://example.com/").tls_server_hostname)

    def test_one_private_answer_rejects_whole_plan(self):
        with self.assertRaisesRegex(ConnectionPlanError, "non_public_address"):
            plan(addresses=["93.184.216.34", "127.0.0.1"])

    def test_ip_literal_must_pin_itself(self):
        self.assertEqual(
            plan("https://93.184.216.34/").addresses, ("93.184.216.34",)
        )
        with self.assertRaisesRegex(ConnectionPlanError, "address_mismatch"):
            plan("https://93.184.216.34/", addresses=["8.8.8.8"])

    def test_bad_inputs_fail_closed(self):
        for kwargs in ({"addresses": []}, {"ttl": 0}, {"ttl": 301}, {"ttl": True}):
            with self.assertRaises(ConnectionPlanError):
                plan(**kwargs)
        with self.assertRaises(ConnectionPlanError):
            plan(addresses=["8.8.8.8"] * 9)
        with self.assertRaises(ConnectionPlanError):
            plan("https://user:pass@example.com/")

    def test_assert_peer_accepts_pinned_peer_and_cert(self):
        assert_peer(plan(), "93.184.216.34",
                    cert_hostname="EXAMPLE.com.", now=NOW + 1)

    def test_assert_peer_rejects_rebinding_expiry_and_cert_mismatch(self):
        p = plan()
        cases = [
            ("127.0.0.1", "example.com", NOW + 1, "peer_not_pinned"),
            ("93.184.216.34", "example.com", NOW + 60, "plan_expired"),
            ("93.184.216.34", "evil.example", NOW + 1, "cert_hostname_mismatch"),
            ("not-an-ip", "example.com", NOW + 1, "bad_peer"),
        ]
        for peer, cert, now, code in cases:
            with self.assertRaisesRegex(ConnectionPlanError, code):
                assert_peer(p, peer, cert_hostname=cert, now=now)


if __name__ == "__main__":
    unittest.main()
