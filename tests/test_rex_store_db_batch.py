import sqlite3

import pytest

from rex.store import NestedTransactionError, Store


def test_nested_managed_raises():
    st=Store()
    with st._tx():
        with pytest.raises(NestedTransactionError):
            with st._tx():
                pass

def test_unmanaged_joins_outer_implicit_transaction():
    st=Store()
    with pytest.raises(RuntimeError):
        with st.db:
            with st._tx(False):
                st.db.execute("INSERT INTO users VALUES('u1','fictional','x',0)")
            raise RuntimeError
    assert st.db.execute("SELECT COUNT(*) FROM users").fetchone()[0]==0

def test_outer_rollback_discards():
    st=Store()
    with pytest.raises(RuntimeError):
        with st._tx():
            st.db.execute("INSERT INTO users VALUES('u1','fictional','x',0)")
            raise RuntimeError
    assert st.db.execute("SELECT COUNT(*) FROM users").fetchone()[0]==0

def test_audit_unique_prev_hash_and_version8():
    st=Store()
    assert st.db.execute("PRAGMA user_version").fetchone()[0]==8
    st.db.execute("INSERT INTO users VALUES('u1','fictional','x',0)")
    st.db.execute("INSERT INTO audit(user_id,event,data,prev_hash,hash,created_at) VALUES('u1','a','{}','p','h1',0)")
    with pytest.raises(sqlite3.IntegrityError):
        st.db.execute("INSERT INTO audit(user_id,event,data,prev_hash,hash,created_at) VALUES('u1','b','{}','p','h2',0)")

def test_reopen_v8_migration_idempotent(tmp_path):
    path=tmp_path/"rex.db"
    Store(path).close()
    st=Store(path)
    assert st.db.execute("PRAGMA user_version").fetchone()[0]==8
