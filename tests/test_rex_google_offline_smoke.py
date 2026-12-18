"""Offline checks on current Rex Google scaffolding, not the proposed test mode.

Run with the standard library: python -m unittest -v tests.test_rex_google_offline_smoke
These checks do not establish tenant isolation, OAuth behavior, or live scope coverage.
"""

import socket
import unittest
from unittest.mock import patch


class GoogleOfflineSmokeTests(unittest.TestCase):
    NOW = 1797584400  # Fixed UTC epoch; no live clock is needed for these checks.

    def setUp(self):
        self.network_guards = []
        for name in (
            "socket", "create_connection", "getaddrinfo", "gethostbyname",
            "gethostbyname_ex", "gethostbyaddr", "getnameinfo",
        ):
            guard = patch.object(socket, name, side_effect=AssertionError(f"network: {name}"))
            mocked = guard.start()
            self.addCleanup(guard.stop)
            self.network_guards.append((name, mocked))

    def tearDown(self):
        for name, mocked in self.network_guards:
            with self.subTest(network_guard=name):
                mocked.assert_not_called()

    def test_preparation_has_no_live_account_or_auth(self):
        from rex.google_readonly import google_readonly_plan, google_scope_manifest

        plan = google_readonly_plan()
        self.assertEqual(plan["mode"], "preparation_only")
        manifests = google_scope_manifest()["services"]
        self.assertEqual(set(manifests), {"gmail", "calendar", "drive"})
        for view in (plan, *manifests.values()):
            for flag in ("live", "oauth_enabled", "network_enabled", "credential_lookup"):
                self.assertIs(view[flag], False, flag)
            self.assertIs(view["read_only"], True)
        self.assertIs(plan["real_account_connections"], False)
        self.assertIs(plan["consent_granted"], False)

    def test_fixed_clock_evidence_is_synthetic_and_repeatable(self):
        from rex.google_readonly import synthetic_fixture_evidence

        evidence = synthetic_fixture_evidence(self.NOW)
        self.assertEqual(evidence, synthetic_fixture_evidence(self.NOW))
        self.assertEqual(set(evidence["services"]), {"gmail", "calendar", "drive"})
        for service, fixture in evidence["services"].items():
            with self.subTest(service=service):
                self.assertEqual(fixture["source"], f"synthetic://{service}")
                self.assertIs(fixture["synthetic"], True)
                self.assertIs(fixture["network_used"], False)
                self.assertIs(fixture["real_account_data"], False)

    def test_unavailable_fixture_is_not_reported_as_complete(self):
        from rex.integrations import fetch_provider

        for provider in ("gmail", "calendar", "drive"):
            for scenario in ("rate_limited", "unavailable"):
                with self.subTest(provider=provider, scenario=scenario):
                    result = fetch_provider(provider, scenario, self.NOW)
                    self.assertEqual(result["mode"], "simulation")
                    self.assertIs(result["live"], False)
                    self.assertEqual(result["status"], scenario)
                    self.assertEqual(result["completeness"], "unavailable")
                    self.assertEqual(result["items"], [])
                    self.assertIn("تجريبي", result["warning"])

    def test_write_stays_blocked_even_with_simulated_approval(self):
        from rex.google_readonly import google_readonly_plan
        from rex.google_write import execute_write_proposal, google_write_proposal
        from rex.integrations import IntegrationError

        with self.assertRaises(IntegrationError):
            google_readonly_plan("gmail.send")
        proposal = google_write_proposal("gmail.send", owner_user_id="synthetic-a", now=self.NOW)
        with self.assertRaisesRegex(IntegrationError, "write execution is blocked"):
            execute_write_proposal(proposal, approved=True)
