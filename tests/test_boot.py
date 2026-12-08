"""Boot guards (live incident 5:34): prod crash-looped because migrate.py shipped with a new
signature while two caller files were left out of the zip. These tests fail on any such drift."""
import ast
from pathlib import Path

APP = Path(__file__).parent.parent / "app"


def test_every_migrate_call_passes_db_store_steps():
    bad = []
    for f in sorted(APP.glob("*.py")):
        tree = ast.parse(f.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and (
                    (isinstance(node.func, ast.Name) and node.func.id == "migrate")
                    or (isinstance(node.func, ast.Attribute) and node.func.attr == "migrate")):
                if len(node.args) != 3:
                    bad.append(f"{f.name}:{node.lineno}")
    assert not bad, f"migrate() calls without (db, store, steps): {bad}"


def test_app_module_imports_cleanly():
    import app.main  # noqa: F401 - importing pulls every store module; a broken caller surfaces here
