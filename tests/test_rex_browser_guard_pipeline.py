import unittest

from rex.browser_guard.pipeline import PipelineError, _run, run_synthetic_read

ADDR = "93.184.216.34"
HTML = ("<html><head><title>صفحة</title><script>x()</script></head>"
        "<body><p>مرحبا بالعالم</p></body></html>").encode()


def hop(**over):
    base = {
        "resolved_addresses": [ADDR], "ttl_seconds": 60,
        "peer_address": ADDR, "cert_hostname": "example.com",
        "status": 200,
        "headers": {"Content-Type": "text/html; charset=utf-8",
                    "Content-Length": str(len(HTML))},
        "body_chunks": [HTML],
    }
    base.update(over)
    return base


class PipelineTests(unittest.TestCase):
    def run_read(self, hops, url="https://example.com/a?secret=1"):
        return _run(url=url, hops=hops, clock=lambda: 1000.0)

    def test_disabled_by_default(self):
        with self.assertRaises(PipelineError) as ctx:
            run_synthetic_read(url="https://example.com/", hops=[hop()])
        self.assertEqual(str(ctx.exception), "disabled")

    def test_ok_html_wrapped_and_audited_without_query(self):
        result = self.run_read([hop()])
        self.assertTrue(result["ok"])
        self.assertIn("مرحبا بالعالم", result["untrusted_text"])
        self.assertNotIn("x()", result["untrusted_text"])
        self.assertNotIn("secret", str(result["audit"]))
        self.assertEqual(result["audit"]["outcome"], "ok")

    def test_redirect_needs_new_pinned_plan(self):
        redir = hop(status=302, headers={"Location": "/b"}, body_chunks=[])
        result = self.run_read([redir, hop()])
        self.assertEqual(result["hops"], 2)
        bad = hop(peer_address="8.8.8.8")
        with self.assertRaises(PipelineError):
            self.run_read([redir, bad])

    def test_https_downgrade_rejected(self):
        redir = hop(status=302,
                    headers={"Location": "http://example.com/b"},
                    body_chunks=[])
        with self.assertRaises(PipelineError):
            self.run_read([redir, hop()])

    def test_private_resolution_rejected(self):
        with self.assertRaises(PipelineError):
            self.run_read([hop(resolved_addresses=["127.0.0.1"],
                               peer_address="127.0.0.1")])

    def test_compressed_and_length_mismatch_rejected(self):
        with self.assertRaises(PipelineError):
            self.run_read([hop(headers={
                "Content-Type": "text/html", "Content-Encoding": "gzip"})])
        with self.assertRaises(PipelineError):
            self.run_read([hop(headers={
                "Content-Type": "text/html", "Content-Length": "3"})])

    def test_redirect_body_and_extra_hops_rejected(self):
        redir = hop(status=302, headers={"Location": "/b"})
        with self.assertRaises(PipelineError):
            self.run_read([redir, hop()])
        with self.assertRaises(PipelineError):
            self.run_read([hop(), hop()])

    def test_plain_text_arabic(self):
        body = "نص عربي".encode("windows-1256")
        result = self.run_read([hop(
            headers={"Content-Type": "text/plain; charset=windows-1256"},
            body_chunks=[body])])
        self.assertIn("نص عربي", result["untrusted_text"])


if __name__ == "__main__":
    unittest.main()
