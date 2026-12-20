import unittest

from rex.browser_guard import ENABLED, PipelineError, run_synthetic_read


class BrowserGuardPackageTests(unittest.TestCase):
    def test_disabled_by_default_and_fails_closed(self):
        self.assertIs(ENABLED, False)
        with self.assertRaisesRegex(PipelineError, '^disabled$'):
            run_synthetic_read(url='https://example.com/', hops=[])


if __name__ == '__main__':
    unittest.main()
