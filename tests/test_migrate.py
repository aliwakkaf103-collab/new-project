"""Tree 1.2.2: the schema-version runner."""
import sqlite3

from app.migrate import add_column_step, migrate, sql_step


def test_fresh_db_applies_steps_in_order_and_records_version():
    db = sqlite3.connect(":memory:")
    v = migrate(db, "t", [(2, add_column_step("t", "extra TEXT DEFAULT ''")),
                     (1, sql_step("CREATE TABLE IF NOT EXISTS t(id INTEGER PRIMARY KEY, name TEXT)"))])
    assert v == 2
    db.execute("INSERT INTO t(id,name,extra) VALUES(1,'a','b')")
    assert db.execute("SELECT extra FROM t WHERE id=1").fetchone()[0] == "b"


def test_rerun_is_a_noop():
    db = sqlite3.connect(":memory:")
    steps = [(1, sql_step("CREATE TABLE IF NOT EXISTS t(id INTEGER PRIMARY KEY)"))]
    migrate(db, "t", steps)
    db.execute("INSERT INTO t(id) VALUES(1)")
    migrate(db, "t", steps)  # must not fail or lose data
    assert db.execute("SELECT count(*) FROM t").fetchone()[0] == 1


def test_existing_prod_schema_baselines_without_error():
    """A database that already has the table AND the later columns (current Railway state, version 0)
    migrates cleanly: nothing breaks, nothing is lost, the version advances."""
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE reminders(id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, task TEXT, "
               "due REAL, sent INTEGER DEFAULT 0, repeat TEXT DEFAULT '', ask INTEGER DEFAULT 0)")
    db.execute("INSERT INTO reminders(chat_id,task,due) VALUES(7,'x',1.0)")
    v = migrate(db, "reminders", [
        (1, sql_step("CREATE TABLE IF NOT EXISTS reminders(id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, "
                     "task TEXT, due REAL, sent INTEGER DEFAULT 0)")),
        (2, add_column_step("reminders", "repeat TEXT DEFAULT ''")),
        (3, add_column_step("reminders", "ask INTEGER DEFAULT 0")),
    ])
    assert v == 3 and db.execute("SELECT task FROM reminders WHERE chat_id=7").fetchone()[0] == "x"


def test_old_schema_gets_the_missing_columns():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE reminders(id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, task TEXT, "
               "due REAL, sent INTEGER DEFAULT 0)")
    migrate(db, "reminders", [(2, add_column_step("reminders", "repeat TEXT DEFAULT ''")),
                 (3, add_column_step("reminders", "ask INTEGER DEFAULT 0"))])
    cols = {r[1] for r in db.execute("PRAGMA table_info(reminders)")}
    assert {"repeat", "ask"} <= cols


def test_two_stores_sharing_one_file_do_not_suppress_each_other():
    """data/app.db is shared by several stores: each store's version is tracked by key, so store B's
    step 1 still runs after store A advanced the file (the bug PRAGMA user_version caused)."""
    db = sqlite3.connect(":memory:")
    migrate(db, "a", [(1, sql_step("CREATE TABLE IF NOT EXISTS ta(id INTEGER PRIMARY KEY)"))])
    migrate(db, "b", [(1, sql_step("CREATE TABLE IF NOT EXISTS tb(id INTEGER PRIMARY KEY)"))])
    db.execute("INSERT INTO tb(id) VALUES(1)")
    assert db.execute("SELECT count(*) FROM tb").fetchone()[0] == 1


def test_web_sessions_old_schema_gets_created_and_ua():
    """The pre-migration web.py schema (sessions without created/ua) upgrades in place."""
    import os
    import tempfile

    from app.web import WebStore
    d = tempfile.mkdtemp()
    path = os.path.join(d, "web.db")
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE web_sessions(h TEXT PRIMARY KEY, chat_id INTEGER, exp REAL)")
    db.execute("INSERT INTO web_sessions VALUES('x', 7, 1.0)")
    db.commit()
    db.close()
    ws = WebStore(path)
    cols = {r[1] for r in ws.db.execute("PRAGMA table_info(web_sessions)")}
    assert {"created", "ua"} <= cols
    assert ws.db.execute("SELECT chat_id FROM web_sessions WHERE h='x'").fetchone()[0] == 7
