import unittest

from rex.browser_guard.request_policy import (
    MAX_REDIRECTS,
    MAX_RESPONSE_BYTES,
    RequestPolicyError,
    ResponseBudget,
    audit_projection,
    decide_request,
    validate_redirect_chain,
    validate_response_headers,
)


class RedirectChainTests(unittest.TestCase):
    def bad(self, initial, locations, code):
        with self.assertRaises(RequestPolicyError) as ctx:
            validate_redirect_chain(initial, locations)
        self.assertEqual(str(ctx.exception), code)

    def test_relative_and_cross_origin_https_hops(self):
        result = validate_redirect_chain(
            "https://example.com/start?token=secret",
            ["/next", "https://www.example.org/final?x=1"],
        )
        self.assertEqual(result, {
            "hops": 2,
            "final_scheme": "https",
            "final_host": "www.example.org",
        })
        self.assertNotIn("secret", repr(result))

    def test_private_redirect_blocked(self):
        self.bad(
            "https://example.com/",
            ["http://169.254.169.254/latest/meta-data/"],
            "non_public_address",
        )

    def test_https_downgrade_blocked(self):
        self.bad("https://example.com/", ["http://example.com/"], "https_downgrade")

    def test_loop_and_limit_blocked(self):
        self.bad("https://example.com/a", ["/b", "/a"], "redirect_loop")
        self.bad(
            "https://example.com/a",
            [f"/{index}" for index in range(MAX_REDIRECTS + 1)],
            "redirect_limit",
        )

    def test_ambiguous_location_blocked(self):
        for location in ("https:\\\\example.com/", " /next", "/next\n"):
            self.bad("https://example.com/", [location], "bad_redirect")


class RequestDecisionTests(unittest.TestCase):
    def test_document_only(self):
        self.assertEqual(
            decide_request("document", "https://example.com/path?q=secret"),
            {"scheme": "https", "host": "example.com"},
        )
        for kind in ("script", "image", "websocket", "service_worker", "form"):
            with self.assertRaises(RequestPolicyError) as ctx:
                decide_request(kind, "https://example.com/")
            self.assertEqual(str(ctx.exception), "blocked_request_kind")

    def test_unknown_kind_fails_closed(self):
        with self.assertRaises(RequestPolicyError) as ctx:
            decide_request("mystery", "https://example.com/")
        self.assertEqual(str(ctx.exception), "unknown_request_kind")


class ResponseHeaderTests(unittest.TestCase):
    def bad(self, status, headers, code):
        with self.assertRaises(RequestPolicyError) as ctx:
            validate_response_headers(status, headers)
        self.assertEqual(str(ctx.exception), code)

    def test_arabic_html_headers(self):
        result = validate_response_headers(200, {
            "Content-Type": "text/html; charset=windows-1256",
            "Content-Encoding": "gzip",
            "Content-Length": "1234",
        })
        self.assertEqual(result["charset"], "windows-1256")
        self.assertEqual(result["declared_length"], 1234)

    def test_bad_status_type_charset_encoding_and_length(self):
        self.bad(500, {"content-type": "text/html"}, "bad_status")
        self.bad(200, {"content-type": "application/pdf"}, "bad_content_type")
        self.bad(200, {"content-type": "text/html; charset=utf-7"}, "bad_charset")
        self.bad(200, {
            "content-type": "text/html",
            "content-encoding": "compress",
        }, "bad_content_encoding")
        self.bad(200, {
            "content-type": "text/html",
            "content-length": str(MAX_RESPONSE_BYTES + 1),
        }, "too_large")
        self.bad(200, {
            "content-type": "text/html; charset=utf-8; charset=windows-1256",
        }, "bad_content_type")
        self.bad(200, {
            "content-type": "text/html",
            "content-length": "10",
            "transfer-encoding": "chunked",
        }, "bad_headers")


class ResponseBudgetTests(unittest.TestCase):
    def test_byte_cap_rejects_whole_read(self):
        budget = ResponseBudget(max_bytes=5)
        self.assertEqual(budget.feed(b"123"), 3)
        with self.assertRaises(RequestPolicyError) as ctx:
            budget.feed(b"456")
        self.assertEqual(str(ctx.exception), "too_large")

    def test_deadline_and_text_bound(self):
        now = [100.0]
        budget = ResponseBudget(
            max_text_chars=4,
            max_elapsed_seconds=10,
            clock=lambda: now[0],
        )
        self.assertEqual(budget.bound_text("abcdef"), ("abcd", True))
        now[0] = 111.0
        with self.assertRaises(RequestPolicyError) as ctx:
            budget.feed(b"x")
        self.assertEqual(str(ctx.exception), "timeout")


class AuditProjectionTests(unittest.TestCase):
    def test_only_safe_fields(self):
        result = audit_projection(
            host="EXAMPLE.com",
            outcome="ok",
            byte_count=123,
            elapsed_ms=45,
            status=200,
        )
        self.assertEqual(result, {
            "host": "example.com",
            "outcome": "ok",
            "byte_count": 123,
            "elapsed_ms": 45,
            "status": 200,
        })

    def test_bad_outcome_and_host_rejected(self):
        with self.assertRaises(RequestPolicyError):
            audit_projection(
                host="example.com", outcome="secret", byte_count=0,
                elapsed_ms=0, status=None,
            )
        with self.assertRaises(RequestPolicyError):
            audit_projection(
                host="127.0.0.1", outcome="blocked_url", byte_count=0,
                elapsed_ms=0, status=None,
            )
        for host in ("example.com/path", "example.com?token=secret",
                     "user@example.com", "example.com:8443"):
            with self.assertRaises(RequestPolicyError):
                audit_projection(
                    host=host, outcome="ok", byte_count=0,
                    elapsed_ms=0, status=200,
                )


if __name__ == "__main__":
    unittest.main()
