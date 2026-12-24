from pathlib import Path
import sys
import types

import pytest

from repo_context.repo import RepoError, estimate_tokens, iter_files, pack, render_tree, resolve_inside, search


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    (tmp_path / "README.md").write_text("# Demo\nA demo project.\n")
    (tmp_path / "pyproject.toml").write_text("[project]\nname='demo'\n")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("def main():\n    return 'hello'\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_app.py").write_text("def test_main():\n    assert True\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "junk.js").write_text("x")
    (tmp_path / "secret.log").write_text("ignored by gitignore")
    (tmp_path / ".gitignore").write_text("*.log\nbuild/\n")
    (tmp_path / "blob.bin").write_bytes(b"\x00\x01\x02")
    return tmp_path


def test_iter_files_skips_ignored_binary_and_default_dirs(repo):
    assert iter_files(repo) == [".gitignore", "README.md", "pyproject.toml", "src/app.py", "tests/test_app.py"]


def test_include_and_exclude_globs(repo):
    assert iter_files(repo, include=["*.py"]) == ["src/app.py", "tests/test_app.py"]
    assert iter_files(repo, include=["*.py"], exclude=["tests/*"]) == ["src/app.py"]


def test_subpath(repo):
    assert iter_files(repo, subpath="src") == ["src/app.py"]


def test_resolve_inside_blocks_escape(repo):
    with pytest.raises(RepoError):
        resolve_inside(repo, "../etc/passwd")
    with pytest.raises(RepoError):
        iter_files(repo, subpath="..")


def test_symlink_escape_is_blocked(repo, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    (outside / "x.txt").write_text("secret")
    (repo / "link").symlink_to(outside)
    with pytest.raises(RepoError):
        resolve_inside(repo, "link/x.txt")
    assert "link" not in " ".join(iter_files(repo))


def test_render_tree():
    out = render_tree(["a/b.py", "a/c.py", "d.md"])
    assert out.splitlines() == ["├── a/", "│   ├── b.py", "│   └── c.py", "└── d.md"]


def test_estimate_tokens_monotonic():
    assert estimate_tokens("") == 0
    assert estimate_tokens("a" * 400) >= 100
    assert estimate_tokens("word " * 100) > estimate_tokens("word " * 10)


def test_estimate_tokens_uses_tiktoken_when_available(monkeypatch):
    calls = []

    class FakeEncoding:
        def encode(self, text: str) -> list[int]:
            calls.append(text)
            return [1, 2, 3, 4, 5]

    fake_tiktoken = types.SimpleNamespace(
        get_encoding=lambda name: FakeEncoding() if name == "cl100k_base" else None
    )
    monkeypatch.setitem(sys.modules, "tiktoken", fake_tiktoken)
    assert estimate_tokens("hello world") == 5
    assert calls == ["hello world"]


def test_estimate_tokens_falls_back_when_tiktoken_missing(monkeypatch):
    monkeypatch.setitem(sys.modules, "tiktoken", None)
    assert estimate_tokens("a" * 40) == 10


def test_pack_prioritizes_readme_and_respects_budget(repo):
    big = pack(repo, budget=10_000)
    assert big.skipped == []
    assert big.included[0] == "README.md"
    small = pack(repo, budget=70)
    assert small.tokens <= 70 + 80  # footer listing is the only allowed overshoot
    assert "README.md" in small.included
    assert small.skipped, "tight budget must skip something"
    assert "Not included (over budget)" in small.text


def test_search_text_and_regex(repo):
    assert search(repo, "HELLO")[0]["path"] == "src/app.py"
    assert search(repo, r"def \w+", regex=True)
    assert search(repo, "nothing-here") == []
    with pytest.raises(RepoError):
        search(repo, "(", regex=True)


def test_gitignore_negation_reincludes_matching_path(repo):
    (repo / "keep.log").write_text("keep me")
    (repo / ".gitignore").write_text("*.log\n!keep.log\n")
    files = iter_files(repo)
    assert "keep.log" in files
    assert "secret.log" not in files


def test_gitignore_negation_that_does_not_match_leaves_ignore_in_place(repo):
    (repo / "keep.log").write_text("still ignored")
    (repo / ".gitignore").write_text("*.log\n!keep.txt\n")
    files = iter_files(repo)
    assert "keep.log" not in files
    assert "secret.log" not in files


@pytest.mark.parametrize("filename", [".cursorignore", ".ignore"])
def test_extra_ignore_file_uses_existing_pattern_syntax(repo, filename):
    (repo / filename).write_text("# context only\n*.py\n!app.py\n/tests/\n")
    (repo / "tests" / "notes.txt").write_text("fixture notes")
    assert iter_files(repo, include=["*.py"]) == ["src/app.py"]
    assert iter_files(repo, subpath="tests") == []
    assert iter_files(repo, subpath="tests/notes.txt") == []


def test_ignore_sources_are_additive(repo):
    (repo / ".cursorignore").write_text("!secret.log\n*.py\n")
    (repo / ".ignore").write_text("!app.py\n")
    assert "secret.log" not in iter_files(repo)
    assert iter_files(repo, include=["*.py"]) == []


def test_pack_pin_orders_files_and_reports_missing(repo):
    result = pack(repo, budget=10_000, pin=["src/app.py", "no-such.py", "src/app.py"])
    assert result.included[0] == "src/app.py"
    assert result.included[1] == "README.md"
    assert "missing pin: no-such.py" in result.text
    assert "## Notes" in result.text


def test_pack_pin_exceeding_budget_is_skipped_and_noted(repo):
    (repo / "huge.txt").write_text("word " * 4000)
    result = pack(repo, budget=80, pin=["huge.txt"])
    assert "huge.txt" not in result.included
    assert "huge.txt" in result.skipped
    assert "pin exceeded budget: huge.txt" in result.text
