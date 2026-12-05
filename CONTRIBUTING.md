# Contributing to mcp-server-repo-context

Thanks for helping. Bug fixes, new tools, better ignore handling, and docs are all welcome. Browse the [good first issues](https://github.com/metraflaxtech-png/mcp-server-repo-context/labels/good%20first%20issue) for a concrete starting point.

## Quick start

```bash
git clone https://github.com/metraflaxtech-png/mcp-server-repo-context.git
cd mcp-server-repo-context
python3 -m pip install -e ".[dev]"
python3 -m pytest
```

Python 3.10+ is required. The package has **no runtime dependencies** and we want to keep it that way.

## Project layout

```
src/repo_context/repo.py     # file walking, ignore rules, token estimate, packing, search (pure functions)
src/repo_context/server.py   # MCP JSON-RPC over stdio: initialize, tools/list, tools/call
src/repo_context/cli.py      # `serve` and `pack` commands
tests/                       # unit tests plus a real stdio subprocess round-trip
```

## Adding an MCP tool

1. Put the logic in `repo.py` as a plain function that takes the repo root and raises `RepoError` for expected problems.
2. Add the tool's entry (name, description, `inputSchema`) to `TOOLS` in `server.py` and a branch in `call_tool`.
3. Expected failures must return an `isError` result, never crash the server or write to stdout (stdout is the protocol channel).
4. Add tests in `tests/` for success, bad input, and path-escape attempts.
5. Update the tool table in `README.md` and the count in the CI smoke test.

## Ground rules

- Every file path from a client goes through `resolve_inside`. No exceptions.
- Never write logs to stdout. Use stderr.
- Keep changes small and tested. Please follow the [Code of Conduct](CODE_OF_CONDUCT.md).
