"""Item 7: every store connection runs WAL + NORMAL sync + busy timeout (durability and no lock errors)."""

from app.migrate import durable_connect


def test_pragmas_applied(tmp_path):
    c = durable_connect(tmp_path / "x.db")
    assert c.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    assert c.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
    assert c.execute("PRAGMA busy_timeout").fetchone()[0] == 5000


def test_memory_db_still_works():
    c = durable_connect(":memory:")
    c.execute("CREATE TABLE t(x)")
    c.execute("INSERT INTO t VALUES(1)")
    assert c.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 1


def test_concurrent_writers_no_locked_error(tmp_path):
    path = tmp_path / "shared.db"
    a, b = durable_connect(path), durable_connect(path)
    a.execute("CREATE TABLE t(x)")
    a.execute("INSERT INTO t VALUES(1)")
    a.commit()
    b.execute("INSERT INTO t VALUES(2)")  # WAL: a second connection writes on the same file
    b.commit()
    assert a.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 2


def test_restore_deletes_stale_wal_sidecars(tmp_path):
    from app.ops import restore_backup
    data = tmp_path / "data"
    data.mkdir()
    (data / "app.db").write_bytes(b"new-restored")
    (data / "app.db-wal").write_bytes(b"stale-wal")
    (data / "app.db-shm").write_bytes(b"stale-shm")
    backup = tmp_path / "backup"
    backup.mkdir()
    (backup / "app.db").write_bytes(b"from-backup")
    restore_backup(backup, data)
    assert (data / "app.db").read_bytes() == b"from-backup"
    assert not (data / "app.db-wal").exists() and not (data / "app.db-shm").exists()
