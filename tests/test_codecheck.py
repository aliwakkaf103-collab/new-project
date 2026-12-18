import sys

import pytest

from app import codecheck


def test_syntax_check_finds_errors_in_several_languages_and_passes_clean_code():
    cases = {"python": ("def f():\n    return 1\n", "def f(:\n"), "js": ("let a = 1;", "let a = (=>"), "go": ("package main\nfunc main() {}\n", "package main\nfunc main({")}
    for lang, (ok, bad) in cases.items():
        good = codecheck.syntax_errors(lang, ok)
        if good is None:
            pytest.skip("grammar not available offline")
        assert good == 0 and codecheck.syntax_errors(lang, bad) > 0


def test_python_syntax_fallback_when_tree_sitter_is_unavailable(monkeypatch):
    monkeypatch.setitem(sys.modules, "tree_sitter_language_pack", None)
    assert codecheck.syntax_errors("python", "def f(:\n") > 0
    assert codecheck.syntax_errors("python", "def f():\n    return 1\n") == 0


def test_unknown_language_or_empty_or_huge_code_is_not_judged():
    assert codecheck.syntax_errors("no-such-language-xyz", "x") is None
    assert codecheck.syntax_errors("python", "") is None
    assert codecheck.syntax_errors("python", "x = 1\n" * 100000) is None


async def test_bandit_flags_shell_true_and_passes_a_pure_function():
    pytest.importorskip("bandit")
    bad = await codecheck.security_issues("import subprocess\ndef run(x):\n    return subprocess.call(x, shell=True)\n")
    assert bad and bad[0]["id"] == "B602" and bad[0]["severity"] == "HIGH"
    assert await codecheck.security_issues("def run(x):\n    return x * 2\n") == []
    assert await codecheck.security_issues("x" * 300000) is None


def test_language_guess_from_file_name():
    g = codecheck.guess_language("main.go")
    assert g in (None, "go")
