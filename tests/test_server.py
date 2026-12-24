import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from repo_context.server import TOOLS, handle, serve


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    (tmp_path / "README.md").write_text("# Demo\n")
    (tmp_path / "app.py").write_text("line1\nline2\nline3\n")
    return tmp_path


def rpc(root, method, params=None, msg_id=1):
    return handle(root, {"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}})


def test_initialize_negotiates_version(root):
    r = rpc(root, "initialize", {"protocolVersion": "2024-11-05"})
    assert r["result"]["protocolVersion"] == "2024-11-05"
    assert r["result"]["serverInfo"]["name"] == "mcp-server-repo-context"
    r = rpc(root, "initialize", {"protocolVersion": "1999-01-01"})
    assert r["result"]["protocolVersion"] == "2025-06-18"


def test_notification_gets_no_reply(root):
    assert handle(root, {"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_tools_list_has_valid_schemas(root):
    tools = rpc(root, "tools/list")["result"]["tools"]
    assert {t["name"] for t in tools} == {"repo_tree", "pack_repo", "read_file", "search_code", "estimate_tokens", "changed_files"}
    for t in TOOLS:
        assert t["description"] and t["inputSchema"]["type"] == "object"


@pytest.mark.parametrize("arguments", [{}, {"sizes": False}, {"sizes": True}])
def test_repo_tree_optional_sizes(tmp_path, arguments):
    (tmp_path / "nested").mkdir()
    (tmp_path / "nested" / "data.txt").write_bytes(b"x" * 4200)
    (tmp_path / "data.txt").write_bytes(b"")
    result = rpc(tmp_path, "tools/call", {"name": "repo_tree", "arguments": arguments})["result"]
    lines = result["content"][0]["text"].splitlines()
    if arguments.get("sizes"):
        assert lines == ["├── nested/", "│   └── data.txt (4.2 KB)", "└── data.txt (0 B)"]
    else:
        assert lines == ["├── nested/", "│   └── data.txt", "└── data.txt"]


def test_repo_tree_sizes_requires_a_boolean(root):
    result = rpc(root, "tools/call", {"name": "repo_tree", "arguments": {"sizes": "false"}})["result"]
    assert result["isError"] and "sizes" in result["content"][0]["text"]


def test_search_context_is_discoverable(root):
    tools = rpc(root, "tools/list")["result"]["tools"]
    schema = next(tool["inputSchema"] for tool in tools if tool["name"] == "search_code")
    assert schema["required"] == ["query"]
    context = schema["properties"]["context"]
    assert (context["type"], context["default"], context["minimum"], context["maximum"]) == ("integer", 0, 0, 10)


@pytest.mark.parametrize("context_args", [{}, {"context": 0}])
def test_search_without_context_is_unchanged(root, context_args):
    result = rpc(root, "tools/call", {"name": "search_code", "arguments": {"query": "line2", **context_args}})["result"]
    assert result == {"isError": False, "content": [{"type": "text", "text": "app.py:2: line2"}]}


@pytest.mark.parametrize(("query", "expected"), [
    ("line1", "> app.py:1: line1\n  app.py:2: line2"),
    ("line2", "  app.py:1: line1\n> app.py:2: line2\n  app.py:3: line3"),
    ("line3", "  app.py:2: line2\n> app.py:3: line3"),
])
def test_search_with_context_clips_to_file_boundaries(root, query, expected):
    result = rpc(root, "tools/call", {"name": "search_code", "arguments": {"query": query, "context": 1}})["result"]
    assert not result["isError"]
    assert result["content"][0]["text"] == expected


def test_search_context_preserves_hit_limit_and_source_indent(root):
    (root / "app.py").write_text("    before\nHit\n" + "x" * 250 + "\nHIT\n")
    args = {"query": "^hit$", "regex": True, "context": 1, "max_results": 1}
    result = rpc(root, "tools/call", {"name": "search_code", "arguments": args})["result"]
    assert result["content"][0]["text"].splitlines() == [
        "  app.py:1:     before", "> app.py:2: Hit", "  app.py:3: " + "x" * 200,
    ]


@pytest.mark.parametrize("line", ["    NEEDLE", " " * 8 + "a" * 192 + "NEEDLE"])
def test_search_context_preserves_existing_hit_preview(root, line):
    (root / "app.py").write_text("    before\n" + line + "\n    after\n")
    args = {"query": "NEEDLE"}
    default = rpc(root, "tools/call", {"name": "search_code", "arguments": args})["result"]
    contextual = rpc(root, "tools/call", {"name": "search_code", "arguments": {**args, "context": 1}})["result"]
    preview = default["content"][0]["text"].split(": ", 1)[1]
    before, matched, after = contextual["content"][0]["text"].splitlines()
    assert before == "  app.py:1:     before"
    assert after == "  app.py:3:     after"
    assert matched.startswith("> app.py:2: ")
    marked_preview = matched.split(": ", 1)[1]
    assert len(marked_preview) <= 200
    assert marked_preview.lstrip() == preview
    assert "NEEDLE" in marked_preview
    if len(line) <= 200:
        assert marked_preview == line


@pytest.mark.parametrize("context", [-1, 11, 1.5, True, "1", None])
def test_search_rejects_invalid_context(root, context):
    result = rpc(root, "tools/call", {"name": "search_code", "arguments": {"query": "line2", "context": context}})["result"]
    assert result["isError"] and "context" in result["content"][0]["text"]


def test_read_file_line_range(root):
    r = rpc(root, "tools/call", {"name": "read_file", "arguments": {"path": "app.py", "start_line": 2, "end_line": 3}})
    assert r["result"]["content"][0]["text"] == "2: line2\n3: line3"


def test_path_escape_is_a_tool_error_not_a_crash(root):
    r = rpc(root, "tools/call", {"name": "read_file", "arguments": {"path": "../../etc/passwd"}})
    assert r["result"]["isError"] is True


def test_missing_argument_and_unknown_tool(root):
    r = rpc(root, "tools/call", {"name": "read_file", "arguments": {}})
    assert r["result"]["isError"] is True
    assert rpc(root, "tools/call", {"name": "nope"})["error"]["code"] == -32602
    assert rpc(root, "bogus/method")["error"]["code"] == -32601


def test_pack_and_search_and_estimate(root):
    pack = rpc(root, "tools/call", {"name": "pack_repo", "arguments": {"budget_tokens": 5000}})["result"]["content"][0]["text"]
    assert "## File: README.md" in pack and "tokens" in pack
    assert "app.py:2: line2" in rpc(root, "tools/call", {"name": "search_code", "arguments": {"query": "line2"}})["result"]["content"][0]["text"]
    assert "files" in rpc(root, "tools/call", {"name": "estimate_tokens", "arguments": {}})["result"]["content"][0]["text"]


def test_serve_handles_garbage_and_blank_lines(root):
    stdin = io.StringIO('\nnot json\n{"jsonrpc":"2.0","id":7,"method":"ping"}\n')
    stdout = io.StringIO()
    serve(root, stdin, stdout)
    lines = [json.loads(x) for x in stdout.getvalue().splitlines()]
    assert lines[0]["error"]["code"] == -32700
    assert lines[1] == {"jsonrpc": "2.0", "id": 7, "result": {}}


def test_real_subprocess_stdio_roundtrip(root):
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "repo_tree", "arguments": {}}},
    ]
    proc = subprocess.run(
        [sys.executable, "-m", "repo_context", "serve", "--root", str(root)],
        input="\n".join(json.dumps(m) for m in msgs) + "\n", capture_output=True, text=True, timeout=30,
    )
    out = [json.loads(x) for x in proc.stdout.splitlines()]
    assert [o["id"] for o in out] == [1, 2]
    assert "app.py" in out[1]["result"]["content"][0]["text"]


@pytest.mark.parametrize("filename", [".cursorignore", ".ignore"])
@pytest.mark.parametrize("target", ["cycle", "broken", "inside", "outside"])
def test_context_ignore_symlink_does_not_break_stdio(root, tmp_path_factory, filename, target):
    link = root / filename
    if target == "cycle":
        destination = link
    elif target == "broken":
        destination = root / "missing.ignore"
    elif target == "inside":
        destination = root / "rules.ignore"
        destination.write_text("app.py\n")
    else:
        destination = tmp_path_factory.mktemp("outside") / "rules.ignore"
        destination.write_text("app.py\n")
    link.symlink_to(destination)

    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
         "params": {"name": "repo_tree", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 2, "method": "ping"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "read_file", "arguments": {"path": "app.py"}}},
    ]
    proc = subprocess.run(
        [sys.executable, "-m", "repo_context", "serve", "--root", str(root)],
        input="\n".join(json.dumps(m) for m in msgs) + "\n",
        capture_output=True, text=True, timeout=30, check=True,
    )
    out = [json.loads(x) for x in proc.stdout.splitlines()]
    assert [o["id"] for o in out] == [1, 2, 3]
    tree = out[0]["result"]
    if target == "outside":
        assert tree["isError"] and "escapes the repository root" in tree["content"][0]["text"]
    else:
        assert not tree["isError"]
        assert ("app.py" in tree["content"][0]["text"]) == (target != "inside")
    assert out[1]["result"] == {}
    assert out[2]["result"] == {"isError": False, "content": [{"type": "text", "text": "1: line1\n2: line2\n3: line3"}]}


def _init_git(root: Path) -> None:
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True, text=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "commit.gpgsign", "false"], cwd=root, check=True, capture_output=True)


def test_tree_filters_tracked_files_using_root_cursorignore(root):
    _init_git(root)
    subprocess.run(["git", "add", "app.py"], cwd=root, check=True)
    (root / ".cursorignore").write_text("app.py\n")

    tree = rpc(root, "tools/call", {"name": "repo_tree"})["result"]
    assert not tree["isError"]
    assert "app.py" not in tree["content"][0]["text"]
    assert "README.md" in tree["content"][0]["text"]


def test_changed_files_lists_commits_and_uncommitted(tmp_path: Path):
    _init_git(tmp_path)
    (tmp_path / "README.md").write_text("# one\n")
    subprocess.run(["git", "add", "README.md"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "first"], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "app.py").write_text("print(1)\n")
    subprocess.run(["git", "add", "app.py"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "second"], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "dirty.txt").write_text("unstaged\n")

    listed = rpc(tmp_path, "tools/call", {"name": "changed_files", "arguments": {}})["result"]["content"][0]["text"]
    assert "app.py" in listed.splitlines()
    assert "dirty.txt" in listed.splitlines()
    assert "README.md" not in listed.splitlines()

    vs_head = rpc(tmp_path, "tools/call", {"name": "changed_files", "arguments": {"base": "HEAD"}})["result"]["content"][0]["text"]
    assert vs_head.splitlines() == ["dirty.txt"]


def test_changed_files_errors_outside_a_git_repo(tmp_path: Path):
    (tmp_path / "README.md").write_text("# not a repo\n")
    r = rpc(tmp_path, "tools/call", {"name": "changed_files", "arguments": {}})
    assert r["result"]["isError"] is True
    assert "not a git repository" in r["result"]["content"][0]["text"]
