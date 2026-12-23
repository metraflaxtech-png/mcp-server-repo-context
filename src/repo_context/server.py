"""A minimal Model Context Protocol server over stdio (newline-delimited JSON-RPC 2.0).

Implements initialize, ping, tools/list and tools/call with no third-party dependencies.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, IO

from . import __version__
from .repo import MAX_SEARCH_CONTEXT, RepoError, changed_files, estimate_tokens, iter_files, pack, read_text, render_tree, resolve_inside, search

SUPPORTED_PROTOCOLS = ["2025-06-18", "2025-03-26", "2024-11-05"]

_COMMON = {
    "include": {"type": "array", "items": {"type": "string"}, "description": "Glob patterns to include, e.g. ['*.py', 'src/**']"},
    "exclude": {"type": "array", "items": {"type": "string"}, "description": "Glob patterns to exclude"},
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "repo_tree",
        "description": "Show the repository directory tree (respects .gitignore). Use first to orient yourself in an unfamiliar codebase.",
        "inputSchema": {"type": "object", "properties": {
            "path": {"type": "string", "description": "Sub-directory, default repo root"},
            "sizes": {"type": "boolean", "default": False, "description": "Append a human-readable size to file names"},
            **_COMMON,
        }},
    },
    {
        "name": "pack_repo",
        "description": "Pack the repo tree plus the most important files into one markdown document that fits a token budget. Skipped files are listed, never truncated silently. Optional pin paths are packed first, in the order given.",
        "inputSchema": {"type": "object", "properties": {"budget_tokens": {"type": "integer", "minimum": 500, "description": "Max estimated tokens (default 8000)"}, "path": {"type": "string", "description": "Sub-directory to pack, default repo root"}, "pin": {"type": "array", "items": {"type": "string"}, "description": "Repo-relative files to pack first, in this order"}, **_COMMON}},
    },
    {
        "name": "read_file",
        "description": "Read one text file by repo-relative path, optionally a line range.",
        "inputSchema": {"type": "object", "properties": {"path": {"type": "string", "description": "Repo-relative file path"}, "start_line": {"type": "integer", "minimum": 1, "description": "First line to return (1-based)"}, "end_line": {"type": "integer", "minimum": 1, "description": "Last line to return (inclusive)"}}, "required": ["path"]},
    },
    {
        "name": "search_code",
        "description": "Search the repository for a text or regex query; returns matching lines with optional surrounding context.",
        "inputSchema": {"type": "object", "properties": {
            "query": {"type": "string", "description": "Text to find (case-insensitive)"},
            "regex": {"type": "boolean", "description": "Treat query as a regular expression"},
            "max_results": {"type": "integer", "minimum": 1, "maximum": 200, "description": "Maximum matches to return (default 50)"},
            "context": {"type": "integer", "minimum": 0, "maximum": MAX_SEARCH_CONTEXT, "default": 0,
                        "description": "Lines to include before and after each match"},
            **_COMMON,
        }, "required": ["query"]},
    },
    {
        "name": "estimate_tokens",
        "description": "Estimate how many LLM tokens a file or directory would cost before you load it.",
        "inputSchema": {"type": "object", "properties": {"path": {"type": "string", "description": "File or directory, default repo root"}, **_COMMON}},
    },
    {
        "name": "changed_files",
        "description": "List files changed on the current branch compared to a base ref (default origin/main, or HEAD~1 if that is missing), plus uncommitted and untracked files. Use this before pack_repo when you only need the current work.",
        "inputSchema": {"type": "object", "properties": {"base": {"type": "string", "description": "Git ref to compare against (default: origin/main, falling back to HEAD~1)"}}},
    },
]


def _text(value: str, is_error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": value}], "isError": is_error}


def call_tool(root: Path, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Run one tool. Expected problems come back as ``isError`` results, not protocol errors."""
    try:
        if name == "repo_tree":
            sizes = args.get("sizes", False)
            if not isinstance(sizes, bool):
                raise RepoError("sizes must be a boolean")
            file_sizes = {} if sizes else None
            paths = iter_files(root, args.get("include"), args.get("exclude"), args.get("path", ""), file_sizes=file_sizes)
            return _text(render_tree(paths, file_sizes) or "(no files)")
        if name == "pack_repo":
            result = pack(root, int(args.get("budget_tokens", 8000)), args.get("include"), args.get("exclude"), args.get("path", ""), args.get("pin"))
            note = f"<!-- ~{result.tokens} tokens, {len(result.included)} files included, {len(result.skipped)} skipped -->\n"
            return _text(note + result.text)
        if name == "read_file":
            target = resolve_inside(root, args["path"])
            if not target.is_file():
                raise RepoError(f"not a file: {args['path']!r}")
            lines = read_text(target).splitlines()
            start = int(args.get("start_line", 1))
            end = int(args.get("end_line", len(lines)))
            if start > end:
                raise RepoError("start_line must be <= end_line")
            body = "\n".join(f"{n}: {line}" for n, line in enumerate(lines[start - 1:end], start))
            return _text(body or "(empty range)")
        if name == "search_code":
            context = args.get("context", 0)
            hits = search(root, args["query"], bool(args.get("regex", False)), args.get("include"),
                          args.get("exclude"), int(args.get("max_results", 50)), context=context)
            if not hits:
                return _text("No matches.")
            if context:
                return _text("\n\n".join(
                    "\n".join(f"{'>' if n == h['line'] else ' '} {h['path']}:{n}: {text}" for n, text in h["context"])
                    for h in hits
                ))
            return _text("\n".join(f"{h['path']}:{h['line']}: {h['text']}" for h in hits))
        if name == "estimate_tokens":
            sub = args.get("path", "")
            target = resolve_inside(root, sub) if sub else root
            if target.is_file():
                return _text(f"{sub}: ~{estimate_tokens(read_text(target))} tokens")
            paths = iter_files(root, args.get("include"), args.get("exclude"), sub)
            total = sum(estimate_tokens(read_text(root / p)) for p in paths)
            return _text(f"{sub or '.'}: ~{total} tokens across {len(paths)} files")
        if name == "changed_files":
            base = args.get("base")
            paths = changed_files(root, None if base in (None, "") else str(base))
            if not paths:
                return _text("(no changed files)")
            return _text("\n".join(paths))
    except KeyError as exc:
        return _text(f"missing required argument: {exc.args[0]}", True)
    except (RepoError, ValueError, OSError) as exc:
        return _text(str(exc), True)
    return _text(f"unknown tool: {name}", True)


def handle(root: Path, message: dict[str, Any]) -> dict[str, Any] | None:
    """Handle one JSON-RPC message; return a response dict, or None for notifications."""
    method = message.get("method")
    msg_id = message.get("id")
    params = message.get("params") or {}

    def ok(result: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    def err(code: int, text: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": text}}

    if msg_id is None:  # notification (e.g. notifications/initialized): no reply
        return None
    if method == "initialize":
        asked = params.get("protocolVersion")
        version = asked if asked in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
        return ok({
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "mcp-server-repo-context", "version": __version__},
        })
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method == "tools/call":
        name = params.get("name")
        if not any(t["name"] == name for t in TOOLS):
            return err(-32602, f"unknown tool: {name}")
        return ok(call_tool(root, name, params.get("arguments") or {}))
    return err(-32601, f"method not found: {method}")


def serve(root: Path, stdin: IO[str] = sys.stdin, stdout: IO[str] = sys.stdout) -> None:
    """Read newline-delimited JSON-RPC from stdin until EOF."""
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
            if not isinstance(message, dict):
                raise ValueError("not an object")
        except ValueError:
            reply: dict[str, Any] | None = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            reply = handle(root, message)
        if reply is not None:
            stdout.write(json.dumps(reply, separators=(",", ":")) + "\n")
            stdout.flush()
