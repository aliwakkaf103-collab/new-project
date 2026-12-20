"""Disabled synthetic policy guard for a future Rex read-only browser.

Importing this package performs no network, DNS, browser, or account
activity. ``ENABLED`` stays False until Instinct reviews the batch and
Ali explicitly approves any live linking.
"""
from .pipeline import ENABLED, PipelineError, run_synthetic_read

__all__ = ["ENABLED", "PipelineError", "run_synthetic_read"]
