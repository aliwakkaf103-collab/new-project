"""Self-modification freeze (external review 5:43, Ali's standing order: implement what is useful).

Risky autonomy is OFF by default and can only be re-enabled by a deliberate code change Ali merges,
never at runtime, never by a prompt or a message. Read-only diagnosis, alerting and owner-approved
forge PRs keep working; every mutation path checks these flags and refuses when frozen."""
from __future__ import annotations

SELF_FIX = False      # operator repairer: sandbox-tested fix PRs for live errors
SELF_MERGE = False    # operator merging its own PRs (incl. libadd auto-merge and the «ادمج» bot command)
SELF_DEPLOY = True    # auto-REVERT of a bad deploy to the previous known-good stays live: Ali pre-authorized
                      # it explicitly (11:13 «طبعا», logged + reported). It is the brake, not the accelerator.

# Paths no automated PR may touch: CI, authentication/allowlist, the vault, the PR machinery and this file.
PROTECTED_PREFIXES = (
    ".github/",
    "app/access.py",
    "app/vault.py",
    "app/userkeys.py",
    "app/autopr.py",
    "app/freeze.py",
)


def protected(path: str) -> bool:
    p = path.lstrip("/")
    return any(p == x or p.startswith(x) for x in PROTECTED_PREFIXES)


def frozen(kind: str) -> bool:
    """True when the named self-modification path is frozen (off)."""
    return not {"fix": SELF_FIX, "merge": SELF_MERGE, "deploy": SELF_DEPLOY}.get(kind, False)
