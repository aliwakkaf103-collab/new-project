"""Optional whole-database and backup encryption for the local Rex prototype.

The database key is a high-entropy 32-byte value, supplied as hex or base64url in
``REX_STORAGE_KEY``.  It is never accepted from a browser request and is never
logged.  SQLCipher is imported lazily so existing plaintext installations keep
working without the optional native module.

Existing plaintext databases must be migrated while the application is stopped.
The migration writes and verifies an encrypted sibling before atomically replacing
the original; it does not leave a plaintext backup behind.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import json
import os
import secrets
import sqlite3
import stat
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

STORAGE_KEY_ENV = "REX_STORAGE_KEY"
ENCRYPTED_BACKUP_FORMAT = "rex-v1-encrypted-backup"
BACKUP_AAD = b"rex-v1-encrypted-backup/v1/AES-256-GCM"
MAX_BACKUP_PLAINTEXT_BYTES = 128 * 1024 * 1024
MAX_BACKUP_CIPHERTEXT_BYTES = MAX_BACKUP_PLAINTEXT_BYTES + 16
_SQLITE_HEADER = b"SQLite format 3\x00"


class StorageError(ValueError):
    """A safe, non-secret storage configuration or authentication error."""


def parse_storage_key(value: str | bytes | None) -> bytes | None:
    """Parse a 32-byte hex/base64url key without retaining a printable copy."""
    if value is None:
        return None
    if isinstance(value, bytes):
        raw = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            if len(text) == 64 and all(char in "0123456789abcdefABCDEF" for char in text):
                raw = bytes.fromhex(text)
            else:
                padded = text + "=" * (-len(text) % 4)
                raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        except (ValueError, UnicodeEncodeError, binascii.Error):
            raise StorageError("storage key must be 32-byte hex or base64url") from None
    else:
        raise StorageError("storage key must be 32-byte hex or base64url")
    if len(raw) != 32:
        raise StorageError("storage key must contain exactly 32 bytes")
    return raw


def storage_key_from_env(environ: Any = None) -> bytes | None:
    """Read only the process environment; never accept a key from request data."""
    env = os.environ if environ is None else environ
    return parse_storage_key(env.get(STORAGE_KEY_ENV))


def _sqlcipher_module() -> Any:
    try:
        import sqlcipher3
    except ImportError:
        raise StorageError(
            "SQLCipher support is not installed; install sqlcipher3-binary"
        ) from None
    return sqlcipher3


def open_sqlcipher(path: str | Path, key: bytes) -> Any:
    """Open a SQLCipher database using a raw 256-bit key, without logging it."""
    module = _sqlcipher_module()
    connection = None
    try:
        connection = module.connect(str(path), check_same_thread=False, timeout=10)
        connection.row_factory = getattr(module, "Row", sqlite3.Row)
        # PRAGMA key does not accept bound parameters.  The value is validated
        # hexadecimal key material, so it cannot become SQL syntax.
        connection.execute(f"PRAGMA key = \"x'{key.hex()}'\"")
        # Force a schema read now so a wrong key fails during unlock, not later
        # during an unrelated PRAGMA or migration statement.
        connection.execute("SELECT count(*) FROM sqlite_master").fetchone()
        return connection
    except Exception:
        if connection is not None:
            with suppress(Exception):
                connection.close()
        raise StorageError(
            "unable to unlock SQLite database; check the storage key"
        ) from None


def database_kind(path: str | Path) -> str:
    """Return new, memory, plaintext, or encrypted/unknown without reading rows."""
    if str(path) == ":memory:":
        return "memory"
    candidate = Path(path)
    if not candidate.exists() or candidate.stat().st_size == 0:
        return "new"
    with candidate.open("rb") as handle:
        header = handle.read(len(_SQLITE_HEADER))
    return "plaintext" if header == _SQLITE_HEADER else "encrypted"


def migrate_plaintext_database(path: str | Path, key: str | bytes) -> None:
    """Migrate an offline plaintext database to SQLCipher, verifying before replace."""
    parsed_key = parse_storage_key(key)
    if parsed_key is None:
        raise StorageError("storage key is not configured")
    candidate = Path(path)
    if database_kind(candidate) != "plaintext":
        raise StorageError("database is not a plaintext SQLite database")
    module = _sqlcipher_module()
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{candidate.name}.", suffix=".encrypting", dir=candidate.parent
    )
    os.close(descriptor)
    os.unlink(temporary_name)
    temporary = Path(temporary_name)
    replaced = False
    try:
        # Checkpoint and close the source before export.  A busy checkpoint means
        # another connection may still be using the database; abort safely.
        source = sqlite3.connect(str(candidate), timeout=10)
        try:
            source.execute("PRAGMA busy_timeout=5000")
            checkpoint = source.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if checkpoint and checkpoint[0]:
                raise StorageError(
                    "close other database connections before migrating encryption"
                )
            expected_version = source.execute("PRAGMA user_version").fetchone()[0]
            expected_objects = source.execute(
                "SELECT count(*) FROM sqlite_master"
            ).fetchone()[0]
        finally:
            source.close()

        connection = module.connect(str(candidate), timeout=10)
        try:
            connection.execute(
                f"ATTACH DATABASE ? AS encrypted KEY \"x'{parsed_key.hex()}'\"",
                (str(temporary),),
            )
            connection.execute("SELECT sqlcipher_export('encrypted')")
            # sqlcipher_export copies schema/data but not the database's
            # user_version pragma; preserve Rex's schema marker explicitly.
            connection.execute(f"PRAGMA encrypted.user_version = {int(expected_version)}")
            connection.execute("DETACH DATABASE encrypted")
        finally:
            connection.close()

        verification = open_sqlcipher(temporary, parsed_key)
        try:
            actual_version = verification.execute("PRAGMA user_version").fetchone()[0]
            actual_objects = verification.execute(
                "SELECT count(*) FROM sqlite_master"
            ).fetchone()[0]
            if (actual_version, actual_objects) != (expected_version, expected_objects):
                raise StorageError("encrypted database verification failed")
        finally:
            verification.close()
        os.chmod(temporary, stat.S_IMODE(candidate.stat().st_mode))
        os.replace(temporary, candidate)
        replaced = True
        # Old WAL sidecars belong to the replaced plaintext database and must not
        # be applied to the new encrypted file.
        for suffix in ("-wal", "-shm"):
            with suppress(OSError):
                Path(f"{candidate}{suffix}").unlink()
    except StorageError:
        raise
    except Exception:
        raise StorageError(
            "database migration failed; the original database was left unchanged"
        ) from None
    finally:
        if not replaced:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass


def _backup_key(key: str | bytes | None) -> bytes:
    parsed = parse_storage_key(key)
    if parsed is None:
        raise StorageError("storage key is not configured")
    return parsed


def encrypt_backup(data: dict[str, Any], key: str | bytes | None) -> dict[str, str | int]:
    """Serialize and authenticate a backup without exposing its plaintext fields."""
    parsed_key = _backup_key(key)
    try:
        plaintext = json.dumps(
            data, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    except (TypeError, ValueError):
        raise StorageError("backup is not JSON serializable") from None
    if len(plaintext) > MAX_BACKUP_PLAINTEXT_BYTES:
        raise StorageError("backup exceeds the encryption size limit")
    nonce = secrets.token_bytes(12)
    ciphertext = AESGCM(parsed_key).encrypt(nonce, plaintext, BACKUP_AAD)
    return {
        "format": ENCRYPTED_BACKUP_FORMAT,
        "version": 1,
        "algorithm": "AES-256-GCM",
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
    }


def decrypt_backup(envelope: Any, key: str | bytes | None) -> dict[str, Any]:
    """Authenticate and decrypt an envelope, rejecting malformed or unknown fields."""
    parsed_key = _backup_key(key)
    expected_fields = {"format", "version", "algorithm", "nonce", "ciphertext"}
    if not isinstance(envelope, dict) or set(envelope) != expected_fields:
        raise StorageError("invalid encrypted backup envelope")
    if (
        envelope["format"] != ENCRYPTED_BACKUP_FORMAT
        or type(envelope["version"]) is not int
        or envelope["version"] != 1
        or envelope["algorithm"] != "AES-256-GCM"
        or not isinstance(envelope["nonce"], str)
        or not isinstance(envelope["ciphertext"], str)
    ):
        raise StorageError("invalid encrypted backup envelope")
    try:
        nonce = base64.b64decode(envelope["nonce"].encode("ascii"), validate=True)
        ciphertext = base64.b64decode(
            envelope["ciphertext"].encode("ascii"), validate=True
        )
    except (UnicodeEncodeError, binascii.Error, ValueError):
        raise StorageError("invalid encrypted backup encoding") from None
    if len(nonce) != 12 or not 16 <= len(ciphertext) <= MAX_BACKUP_CIPHERTEXT_BYTES:
        raise StorageError("invalid encrypted backup size")
    try:
        plaintext = AESGCM(parsed_key).decrypt(nonce, ciphertext, BACKUP_AAD)
        data = json.loads(plaintext.decode("utf-8"))
    except (InvalidTag, ValueError, UnicodeDecodeError, json.JSONDecodeError):
        raise StorageError("encrypted backup authentication failed") from None
    if not isinstance(data, dict):
        raise StorageError("decrypted backup is not an object")
    return data


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate Rex's plaintext SQLite file")
    parser.add_argument("path", help="path to the offline plaintext database")
    args = parser.parse_args()
    try:
        key = storage_key_from_env()
        if key is None:
            parser.error(f"{STORAGE_KEY_ENV} is required")
        migrate_plaintext_database(args.path, key)
    except StorageError as exc:
        parser.error(str(exc))
    print("Database migrated to SQLCipher; key material was not displayed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "ENCRYPTED_BACKUP_FORMAT",
    "STORAGE_KEY_ENV",
    "StorageError",
    "database_kind",
    "decrypt_backup",
    "encrypt_backup",
    "migrate_plaintext_database",
    "open_sqlcipher",
    "parse_storage_key",
    "storage_key_from_env",
]
