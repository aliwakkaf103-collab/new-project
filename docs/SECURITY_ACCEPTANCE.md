# Rex local security acceptance evidence

- **Date:** 2026-12-18 UTC
- **Scope:** local prototype regression evidence only
- **Data:** synthetic identities, synthetic values, fixed synthetic keys
- **Execution:** in-memory stores and pytest temporary directories; no external services
- **Runtime changes:** none in this increment

This document is an executable-evidence index, not a production security
certification. The tests in `tests/test_rex_security_acceptance.py` and
`tests/test_rex_backup_failure_drills.py` are the source of truth. They exercise
FastAPI's local test client and the real local store/crypto code. They do not
contact a provider, read credentials, use OAuth, synchronize data, or invoke
live OCR, semantic, office, search, conversion, voice, or messaging services.

## Threat model

| ID | Asset / threat | Existing control under test | Evidence | Residual limit / required deployment assumption |
| --- | --- | --- | --- | --- |
| TM-01 | Stolen or guessed session cookie | Cryptographically random bearer token; SHA-256 token hash at rest; eight-hour server-side expiry; logout drops the presented token | SC-01, SC-03, SC-04 | A valid bearer token remains usable until expiry or revocation. HTTPS and safe cookie handling are required; this is not proof against token theft. |
| TM-02 | Session fixation / stale session after authentication | Signup and login issue a fresh random token and a new server-side session | SC-02, SC-07 | Login does not globally revoke every other existing session. A separate global-revocation policy would be needed if that is required. |
| TM-03 | Cross-site request forgery | Mutation routes require the session's CSRF value in `X-Rex-CSRF`, compared with `hmac.compare_digest`; cookie is SameSite=Lax; cross-origin CORS is not enabled | SC-04, SC-05, SC-06, SC-08 | The CSRF value is intentionally available to same-origin JavaScript. XSS, a real-browser CORS test, CSP, and HSTS are outside this local test. |
| TM-04 | Cross-owner reads, writes, or restore targeting | Store/API operations use the authenticated owner; CSRF tokens are owner-bound; restore targets only the current owner | SC-06, BD-06 | Backup import is intentionally portable: importing a backup replaces the importing owner's rows, never the source owner's rows. |
| TM-05 | Backup tampering, wrong key, malformed envelope | Strict envelope fields/types, strict base64 and size checks, AES-256-GCM authentication with domain-separated AAD | BD-01, BD-02, BD-03 | Encryption does not provide key rotation, recovery, or protection from a compromised key. |
| TM-06 | Authenticated but malicious domain backup | Decrypted backup is fully validated before the restore transaction; invalid sections fail closed | BD-04 | Legacy open JSON backups remain accepted by the existing API contract. They still require CSRF and explicit confirmation and need separate secure handling. |
| TM-07 | Failure after restore writes begin | Owner-scoped restore runs in one database transaction; a locally injected extraction fault rolls back prior deletes/inserts | BD-07 | Injected-fault rollback only: this does not prove application recovery after a real crash or power loss, and is not a distributed-transaction test. |
| TM-08 | Wrong/missing database key or plaintext fallback | SQLCipher unlock failures are converted to safe storage errors; no plaintext fallback is allowed | BD-08; existing `tests/test_rex_storage_encryption.py` | SQLCipher is an optional native dependency. Deployments must install it and use the documented offline migration for plaintext databases. |
| TM-09 | Authentication abuse | Existing hashed, expiring per-process authentication rate limits and shared signup/login window | Existing `tests/test_rex_security.py` | The limiter is per process and is not distributed identity proofing or a production abuse policy. |

## Session and CSRF regression matrix

All rows use synthetic accounts and local temporary/in-memory state. `SC-05`
is parameterized, so each case has its own pytest node.

| ID | Case | Request / setup | Expected and asserted result |
| --- | --- | --- | --- |
| SC-01 | Cookie and token storage | Signup over local HTTP | `HttpOnly`, `SameSite=lax`, `Path=/`, eight-hour Max-Age; raw token is not the database token hash |
| SC-02 | Secure transport cookie | HTTPS test client and HTTPS-forwarded signup | `Secure` is present in both cases; proxy header still requires deployment sanitization |
| SC-03 | Missing, unknown, expired session | Anonymous request, unknown cookie, then advance the injected clock past expiry | HTTP 401 in every case; expired server-side session is removed |
| SC-04 | Logout | Logout without CSRF, then with the owner's CSRF value | Missing CSRF gives 403 and preserves the session; valid logout gives 200, clears the cookie, and the next read gives 401 |
| SC-05-missing | Missing CSRF | Authenticated memory mutation without header | 403; no memory row is created |
| SC-05-empty | Empty CSRF | Authenticated memory mutation with an empty header | 403; no memory row is created |
| SC-05-wrong | Wrong CSRF | Authenticated memory mutation with a synthetic wrong value | 403; no memory row is created |
| SC-05-cross-origin | Cross-origin request without header | `Origin: https://attacker.invalid` and no CSRF header | 403; no memory row is created |
| SC-05-valid | Valid same-owner CSRF | Authenticated memory mutation with the session's CSRF value | 201; exactly the synthetic row is created |
| SC-06 | Owner isolation | Two independent synthetic clients and users; cross-use of each other's CSRF token | Both cross-use attempts give 403; each owner sees only their own value |
| SC-07 | Fresh login token | Login after signup with the same synthetic credentials | A different token is issued and the new session can read `/api/me` |
| SC-08 | Response security headers / CORS | Authenticated read with an untrusted Origin plus a mutation without CSRF | `nosniff`, `no-referrer`, `DENY`, API `no-store`, no `Access-Control-Allow-Origin`; mutation is rejected |

## Encrypted-backup failure drills

| ID | Injected fault | Required result | Regression evidence |
| --- | --- | --- | --- |
| BD-01 | Valid synthetic encrypted export | Exact strict envelope shape; plaintext value and key hex are absent from serialized envelope; authenticated round trip succeeds | `test_bd_01_envelope_authenticates_without_exposing_synthetic_plaintext` |
| BD-02 | Ciphertext bit flip, short nonce, wrong algorithm, boolean version, extra field, invalid base64, empty ciphertext | Every envelope is rejected; the original synthetic memory remains unchanged after every attempt | `test_bd_02_tampered_and_malformed_envelopes_fail_without_mutation` |
| BD-03 | Envelope created with one key, restored into a store using another key | Authentication fails; the target owner's original value remains unchanged | `test_bd_03_wrong_key_fails_closed_without_touching_target_state` |
| BD-04 | Valid AES-GCM envelope containing an invalid decrypted domain backup | Post-decryption validation rejects it before any old row is deleted | `test_bd_04_authenticated_but_invalid_plaintext_is_rejected_before_mutation` |
| BD-05 | Restore with `confirm: false`, missing CSRF, or wrong CSRF | 400/403 protective responses respectively; the examined state is unchanged and no restore occurs; a later confirmed, valid request succeeds. BD-05 does not prove the order in which decryption is called (despite the test name); any ordering statement is separate code-reading evidence, not this test | `test_bd_05_restore_requires_confirmation_and_csrf_before_decryption` |
| BD-06 | Backup from synthetic owner A imported by synthetic owner B | Only B's rows are replaced; A's rows remain intact; no envelope-supplied owner target is honored | `test_bd_06_restore_is_portable_but_cannot_target_another_owner` |
| BD-07 | Local retained-text extraction raises after restore writes have begun (injected fault) | The exception is surfaced as a safe store error and the whole transaction rolls back, including the original file. This is rollback under an injected fault, distinct from application recovery after a real crash/power loss, which BD-07 does not test | `test_bd_07_write_stage_fault_rolls_back_the_entire_restore` |
| BD-08 | Reopen an encrypted SQLCipher file with a wrong key and with no key | Both opens fail; the original encrypted bytes do not change and no plaintext fallback occurs | `test_bd_08_sqlcipher_wrong_or_missing_key_never_falls_back_to_plaintext` |

## Reproduction and result

From the repository root, with the project dependencies installed:

```sh
python -m pytest -q \
  tests/test_rex_security_acceptance.py \
  tests/test_rex_backup_failure_drills.py
```

Historical focused result from the original PR #27 run (local Python 3.11
with SQLCipher installed): **20 passed in 6.88s**. This count is historical
and is not claimed for the successor head. If the optional native SQLCipher module is unavailable,
the eight BD tests are explicitly skipped rather than silently treated as
passing; the SC tests still run.

Historical full-repository result from the original PR #27 run: **1746
passed, 10 skipped, 16 deselected, 30 warnings in 158.70s**. This count is
historical, predates later merges, and is not claimed for the successor head;
the hosted CI run on the successor head is the current full-suite proof. The complete output is retained locally in
`/tmp/security-acceptance-full.log`; it is not a committed artifact.

## Honest acceptance boundary

These are local regression drills, not a penetration test, real-browser audit,
key-management design, disaster-recovery certification, or live integration
test. No external service was used. Existing simulation-only behavior, owner
isolation, explicit confirmations, and inert local text/search/conversion paths
are unchanged. OCR, semantic, and office work remains preparation/design/contracts,
never a live capability claim.
