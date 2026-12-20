"""Fictional-data tests: pure file reads + long-task attach allowlist."""
import ast
import pathlib

TOOLS = pathlib.Path("rex/tools.py").read_text()
STORE = pathlib.Path("rex/store.py").read_text()


def test_allowlist_exact_three():
    tree = ast.parse(TOOLS)
    for node in tree.body:
        if isinstance(node, ast.Assign) and node.targets[0].id == "LONG_TASK_ATTACH_TOOLS":
            assert {e.value for e in node.value.elts} == {
                "memory.search", "file.search", "reminder.parse"}
            return
    raise AssertionError("allowlist missing")


def test_excluded_never_allowlisted():
    for name in ["people.detail", "file.delete", "brief.local",
                 "conversation.history", "memory.list", "file.summarise"]:
        assert f'"{name}"' not in TOOLS.split("LONG_TASK_ATTACH_TOOLS = {")[1].split("}")[0]


def test_reads_do_not_purge():
    for fn in ["def list_files", "def get_file", "def get_retained_file_text"]:
        body = STORE.split(fn)[1].split("\n    def ")[0]
        assert "purge_expired_retention" not in body, fn


def test_purge_only_on_write_path():
    body = STORE.split("def set_file_retention")[1].split("\n    def ")[0]
    assert "purge_expired_retention" in body


def test_attach_enforced_all_points():
    assert STORE.count("LONG_TASK_ATTACH_TOOLS") >= 3  # attach/advance/restore
    assert "attach_not_allowed" in STORE and "attach_not_allowed" in TOOLS


def test_retained_cap_4000():
    assert "len(encoded) > 4000" in STORE and '"truncated": True' in STORE
