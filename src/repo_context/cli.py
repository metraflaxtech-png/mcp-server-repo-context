"""Command line entry point: run the MCP server, or use the same engine directly."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .repo import RepoError, pack
from .server import serve


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mcp-server-repo-context", description="MCP server that gives AI coding agents token-budgeted repository context.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command")
    serve_p = sub.add_parser("serve", help="Run the MCP server on stdio (default)")
    serve_p.add_argument("--root", default=".", help="Repository root to expose (default: current directory)")
    pack_p = sub.add_parser("pack", help="Print a token-budgeted repo pack to stdout (no MCP client needed)")
    pack_p.add_argument("--root", default=".")
    pack_p.add_argument("--budget", type=int, default=8000, help="Estimated token budget")
    pack_p.add_argument("--include", action="append", default=None, help="Glob to include (repeatable)")
    pack_p.add_argument("--exclude", action="append", default=None, help="Glob to exclude (repeatable)")
    pack_p.add_argument("--format", choices=["markdown", "json"], default="markdown", help="Output format (default: markdown)")
    pack_p.add_argument("--pin", action="append", default=None, help="Repo-relative file to pack first (repeatable)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    command = args.command or "serve"
    root = Path(getattr(args, "root", ".")).resolve()
    if not root.is_dir():
        print(f"error: root is not a directory: {root}", file=sys.stderr)
        return 2
    if command == "pack":
        try:
            result = pack(root, args.budget, args.include, args.exclude, pin=args.pin)
        except RepoError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        if args.format == "json":
            payload = {
                "tokens": result.tokens,
                "included": result.included,
                "skipped": result.skipped,
                "text": result.text,
            }
            print(json.dumps(payload, indent=2))
        else:
            sys.stdout.write(result.text)
            print(f"\n<!-- ~{result.tokens} tokens, {len(result.included)} files included, {len(result.skipped)} skipped -->", file=sys.stderr)
        return 0
    serve(root)
    return 0
