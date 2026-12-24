# mcp-server-repo-context

**MCP server (Model Context Protocol) that gives Claude Code, Cursor, and other AI coding agents token-budgeted repository context: a directory tree, the files that matter most, code search, and token estimates. Python, zero dependencies.**

[![CI](https://github.com/metraflaxtech-png/mcp-server-repo-context/actions/workflows/ci.yml/badge.svg)](https://github.com/metraflaxtech-png/mcp-server-repo-context/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![Dependencies: none](https://img.shields.io/badge/dependencies-none-brightgreen)
![MCP](https://img.shields.io/badge/MCP-stdio%20server-8A2BE2)

AI coding agents waste tokens wandering around a repo. This MCP server lets the agent ask for exactly what it needs: *"show me the tree"*, *"pack the repo into 8,000 tokens"*, *"search for `create_app`"*, *"how many tokens is `src/`?"*. Everything is read-only and confined to the repository root.

## Quick start (under a minute)

Install straight from GitHub (needs Python 3.10+):

```bash
pipx install git+https://github.com/metraflaxtech-png/mcp-server-repo-context.git
# or: uvx --from git+https://github.com/metraflaxtech-png/mcp-server-repo-context.git mcp-server-repo-context --help
```

**Claude Code**

```bash
claude mcp add repo-context -- mcp-server-repo-context serve --root .
```

**Cursor** (`.cursor/mcp.json` in your project)

```json
{
  "mcpServers": {
    "repo-context": {
      "command": "mcp-server-repo-context",
      "args": ["serve", "--root", "."]
    }
  }
}
```

**Claude Desktop and other MCP clients**: use the same `command` and `args`, with an absolute path for `--root`.

No MCP client handy? Use the same engine from the terminal:

```bash
mcp-server-repo-context pack --budget 8000 --pin src/app.py > context.md   # paste into any LLM; --pin is optional
mcp-server-repo-context pack --budget 8000 --format json > context.json
```

## Tools

| Tool | What it does |
| --- | --- |
| `repo_tree` | Directory tree, respecting `.gitignore` and skipping `node_modules`, `.git`, build output, lockfiles, binaries. Names only by default; pass `{"sizes": true}` to append sizes to files (e.g. `data.txt (4.2 KB)`, where 1 KB = 1,000 bytes). Directories stay unlabeled |
| `pack_repo` | Tree plus the most important files in one markdown document that fits `budget_tokens`. README and manifests first, tests last. Optional `pin` paths are packed first, in the order given; missing pins are listed in a note. Files that do not fit are listed, never silently truncated |
| `read_file` | One file by repo-relative path, optional line range, with line numbers |
| `search_code` | Case-insensitive text or regex search returning `path:line: text`. Optional `context` (0–10, default 0) shows that many lines before and after each hit; `>` marks the match in each block. |
| `estimate_tokens` | Estimated token cost of a file or directory before you load it |
| `changed_files` | Files changed on this branch vs `base` (default `origin/main`, or `HEAD~1` if that ref is missing), plus uncommitted and untracked files |

`include` / `exclude` glob lists (for example `["*.py"]`) work on `repo_tree`, `pack_repo`, `search_code`, and `estimate_tokens`.

## Example output

`mcp-server-repo-context pack --budget 300` on a small project:

````text
<!-- ~98 tokens, 4 files included, 0 skipped -->
# Repository: demo

## Tree

```
├── src/
│   └── app.py
├── tests/
│   └── test_app.py
├── README.md
└── pyproject.toml
```

## File: README.md

```
# Demo API
A tiny Flask-style demo.
```
...
````

A `search_code` call over stdio:

```text
> {"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"search_code","arguments":{"query":"create_app"}}}
< {"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"src/app.py:1: def create_app():"}],"isError":false}}
```

## FAQ

**What is an MCP server?**
The [Model Context Protocol](https://modelcontextprotocol.io) is an open standard for connecting AI assistants to tools and data. An MCP server exposes tools; clients such as Claude Code and Cursor call them.

**How do I add an MCP server to Claude Code?**
`claude mcp add <name> -- <command> <args>`. For this server: `claude mcp add repo-context -- mcp-server-repo-context serve --root .`

**How do I add an MCP server to Cursor?**
Add an entry under `mcpServers` in `.cursor/mcp.json`, as shown in the quick start.

**How are tokens counted?**
By default, with a fast, dependency-free estimate (roughly 4 characters per token). For exact token counts using `cl100k_base`, install the optional extra: `pip install mcp-server-repo-context[tiktoken]`.

**Is it safe to point at a private repo?**
It is read-only, runs locally over stdio, makes no network calls, and rejects any path that escapes the root (including via symlinks). It does not read files over 256 KB or binary files. Still, whatever the agent reads goes to your model provider, so scope `--root` and `exclude` globs accordingly.

**Does it work with other agents?**
Any client that speaks MCP over stdio should work. It implements `initialize`, `ping`, `tools/list`, and `tools/call` (protocol versions 2025-06-18, 2025-03-26, 2024-11-05).

**Which ignore files are used when scanning?**
Tree, packing, search, and directory token estimates use the repository root’s `.gitignore`, plus `.cursorignore` and `.ignore` when present. All three support names, globs, trailing-slash directories, anchored paths, and `!pattern`. Within each file the last matching rule wins. In a scan starting at the repository root, an exclusion from any of the three files keeps a matching path out, even if tracked by Git. For example, put `generated/` in `.cursorignore` to leave tracked build output out of a context pack.

When a scan starts at an explicitly selected subdirectory, the new context ignore files also exclude directories along that path; existing `.gitignore` behavior is unchanged, so selecting a subdirectory inside a directory pruned only by `.gitignore` can still list its contents. These are discovery filters, not access controls. Reading or estimating an explicitly named file and listing Git changes are separate operations.

## Development

```bash
python3 -m pip install -e ".[dev]"
python3 -m pytest
```

CI runs the tests on Python 3.10–3.13 plus a real stdio smoke test. See [CONTRIBUTING.md](CONTRIBUTING.md) and the [good first issues](https://github.com/metraflaxtech-png/mcp-server-repo-context/labels/good%20first%20issue). Questions or ideas? Open a [discussion](https://github.com/metraflaxtech-png/mcp-server-repo-context/discussions). Please follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Contributors

Thanks to everyone who has contributed:

- [@s1reyash](https://github.com/s1reyash) — optional `tiktoken` tokenizer for exact token counts, and `pack --format json`

## License

[MIT](LICENSE) © 2026 Sangram More

## More from metraflaxtech-png

- [llm-output-extract](https://github.com/metraflaxtech-png/llm-output-extract): extract and validate structured output from LLM replies (Markdown fences, broken JSON, XML/tool-call tags, JSON Schema checks)
- [claude-code-subagents](https://github.com/metraflaxtech-png/claude-code-subagents): ready-to-use Claude Code subagents (code-reviewer, test-writer, doc-updater, debugger, security-auditor) plus a subagent front matter linter
- [claude-code-hooks-starter](https://github.com/metraflaxtech-png/claude-code-hooks-starter): tested Claude Code hooks that block secret-file edits, auto-format after edits, and run tests on Stop
- [mcp-server-test-runner](https://github.com/metraflaxtech-png/mcp-server-test-runner): MCP server that lets AI coding agents run your tests (pytest, go test, cargo, Jest, Vitest) and get structured failures
- [agent-toolbelt](https://github.com/metraflaxtech-png/agent-toolbelt): ready-to-use skills, rules, and prompts for AI coding agents (Claude Code, Cursor, AGENTS.md)
- [prompttest](https://github.com/metraflaxtech-png/prompttest): regression-test LLM prompts with YAML suites in CI
- [agents-md-sync](https://github.com/metraflaxtech-png/agents-md-sync): one source for AGENTS.md, CLAUDE.md, Cursor rules, and Copilot instructions
- [mcp-server-docs-search](https://github.com/metraflaxtech-png/mcp-server-docs-search): MCP server that lets AI agents search your local Markdown docs
- [llm-tool-schema-lint](https://github.com/metraflaxtech-png/llm-tool-schema-lint): lint LLM function-calling and MCP tool schemas before your model sees them
- [mcp-server-git-history](https://github.com/metraflaxtech-png/mcp-server-git-history): MCP server giving AI coding agents read-only git history (blame, line history, churn)
