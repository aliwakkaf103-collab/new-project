"""14.1.4: reaction tracking store."""
from app.reactions import ReactionStore


def test_set_and_summary_counts_current_state_only():
    st = ReactionStore()
    st.set(7, 100, ["❤", "👍"])
    st.set(7, 101, ["❤"])
    assert st.summary(7) == {"❤": 2, "👍": 1}
    st.set(7, 100, ["👎"])  # changed his mind: replaces, never double-counts
    assert st.summary(7) == {"❤": 1, "👎": 1}
    st.set(7, 100, [])  # removed entirely: row gone
    assert st.summary(7) == {"❤": 1}


def test_per_user_and_drop_chat():
    st = ReactionStore()
    st.set(7, 1, ["❤"])
    st.set(8, 1, ["👍"])
    assert st.summary(8) == {"👍": 1}
    assert st.drop_chat(7) == 1 and st.summary(7) == {}
