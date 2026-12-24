"""Repository scanning helpers: file walking, ignore rules, token estimates, packing.

Everything here is pure standard library and confined to a single root directory.
"""

from __future__ import annotations

import fnmatch
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_IGNORE_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", ".tox",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", "dist", "build", "target",
    ".next", ".cache", ".idea", ".vscode", "coverage",
}
DEFAULT_IGNORE_FILES = {".DS_Store", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "Cargo.lock", "uv.lock"}
MAX_FILE_BYTES = 256 * 1024
MAX_SEARCH_CONTEXT = 10
# Higher number = packed earlier when a budget forces choices.
PRIORITY_NAMES = {
    "readme.md": 100, "agents.md": 100, "claude.md": 100, "pyproject.toml": 80,
    "package.json": 80, "cargo.toml": 80, "go.mod": 80, "makefile": 60, "dockerfile": 60,
}


class RepoError(Exception):
    """Raised for expected, user-facing problems (bad path, escape attempt)."""


def estimate_tokens(text: str) -> int:
    """Count tokens using ``tiktoken`` (``cl100k_base``) when installed, or fall back to a ~4 chars/token heuristic."""
    if not text:
        return 0
    try:
        import tiktoken

        enc = tiktoken.get_encoding("cl100k_base")
        return len(enc.encode(text))
    except Exception:
        pass
    by_chars = (len(text) + 3) // 4
    by_words = int(len(text.split()) / 1.3)
    return max(by_chars, by_words)


def resolve_inside(root: Path, rel: str) -> Path:
    """Resolve ``rel`` under ``root`` and refuse anything that escapes it (including via symlinks)."""
    root = root.resolve()
    target = (root / rel).resolve()
    if target != root and root not in target.parents:
        raise RepoError(f"path escapes the repository root: {rel!r}")
    return target


def _load_ignore_file(path: Path) -> list[tuple[bool, str]]:
    """Return ``(negated, pattern)`` entries from one ignore file, in order."""
    if not path.is_file():
        return []
    patterns: list[tuple[bool, str]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("!"):
            body = line[1:]
            if body:
                patterns.append((True, body))
        else:
            patterns.append((False, line))
    return patterns


def _load_context_ignore(root: Path, name: str) -> list[tuple[bool, str]]:
    try:
        path = resolve_inside(root, name)
    except RuntimeError:
        # Path.resolve() raises for symlink loops on Python 3.10–3.12.
        # Like a missing or non-file ignore config, a loop supplies no rules.
        return []
    return _load_ignore_file(path)


def _pattern_matches(rel: str, is_dir: bool, pat: str) -> bool:
    """Small subset of gitignore: names, globs, trailing-slash dir rules, and anchored paths."""
    dir_only = pat.endswith("/")
    pat = pat.rstrip("/")
    if dir_only and not is_dir:
        return False
    anchored = pat.startswith("/") or "/" in pat
    pat = pat.lstrip("/")
    name = rel.rsplit("/", 1)[-1]
    if anchored:
        return fnmatch.fnmatch(rel, pat)
    return fnmatch.fnmatch(name, pat)


def _matches_gitignore(rel: str, is_dir: bool, patterns: list[tuple[bool, str]]) -> bool:
    """Apply patterns in order: a later ``!pattern`` un-ignores a matching path."""
    ignored = False
    for negated, pat in patterns:
        if _pattern_matches(rel, is_dir, pat):
            ignored = not negated
    return ignored


def matches_any(rel: str, globs: list[str] | None) -> bool:
    if not globs:
        return False
    name = rel.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(rel, g) or fnmatch.fnmatch(name, g) for g in globs)


def is_binary(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return b"\0" in handle.read(2048)
    except OSError:
        return True


def iter_files(root: Path, include: list[str] | None = None, exclude: list[str] | None = None, subpath: str = "",
               *, file_sizes: dict[str, int] | None = None):
    """List sorted text paths, optionally collecting their already-checked byte sizes."""
    root = root.resolve()
    start = resolve_inside(root, subpath) if subpath else root
    if not start.exists():
        raise RepoError(f"path does not exist: {subpath!r}")
    git_rules = _load_ignore_file(root / ".gitignore")
    context_rules = [
        _load_context_ignore(root, name) for name in (".cursorignore", ".ignore")
    ]
    rules = [group for group in [git_rules, *context_rules] if group]

    def ignored(rel: str, is_dir: bool) -> bool:
        return any(_matches_gitignore(rel, is_dir, group) for group in rules)

    # A subpath starts the walk below the usual directory-pruning checks.
    # Honor context exclusions there too, without changing .gitignore-only behavior.
    if subpath and any(context_rules):
        directory = start if start.is_dir() else start.parent
        while directory != root:
            rel = directory.relative_to(root).as_posix()
            if any(_matches_gitignore(rel, True, group) for group in context_rules):
                return []
            directory = directory.parent
    results: list[str] = []
    if start.is_file():
        walker = [(start.parent, [], [start.name])]
    else:
        walker = os.walk(start, followlinks=False)
    for dirpath, dirnames, filenames in walker:
        base = Path(dirpath)
        rel_base = base.relative_to(root).as_posix() if base != root else ""
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in DEFAULT_IGNORE_DIRS
            and not ignored(f"{rel_base}/{d}".lstrip("/"), True)
        )
        for fname in sorted(filenames):
            rel = f"{rel_base}/{fname}".lstrip("/")
            full = base / fname
            if fname in DEFAULT_IGNORE_FILES or full.is_symlink():
                continue
            if ignored(rel, False) or matches_any(rel, exclude):
                continue
            if include and not matches_any(rel, include):
                continue
            try:
                size = full.stat().st_size
                if size > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            if is_binary(full):
                continue
            results.append(rel)
            if file_sizes is not None:
                file_sizes[rel] = size
    return sorted(results)


def render_tree(paths: list[str], file_sizes: dict[str, int] | None = None) -> str:
    """Render repo-relative paths as an indented directory tree."""
    tree: dict = {}
    for p in paths:
        node = tree
        for part in p.split("/"):
            node = node.setdefault(part, {})
    lines: list[str] = []

    def walk(node: dict, prefix: str, parent: str) -> None:
        items = sorted(node.items(), key=lambda kv: (not kv[1], kv[0]))
        for i, (name, child) in enumerate(items):
            last = i == len(items) - 1
            rel = parent + name
            suffix = "/" if child else ""
            if not child and file_sizes is not None:
                size = file_sizes[rel]
                suffix = f" ({size} B)" if size < 1000 else f" ({size / 1000:.1f} KB)"
            lines.append(f"{prefix}{'└── ' if last else '├── '}{name}{suffix}")
            if child:
                walk(child, prefix + ("    " if last else "│   "), rel + "/")

    walk(tree, "", "")
    return "\n".join(lines)


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def priority(rel: str) -> tuple[int, int, str]:
    name = rel.rsplit("/", 1)[-1].lower()
    base = PRIORITY_NAMES.get(name, 0)
    depth = rel.count("/")
    if rel.startswith(("tests/", "test/")) or "/tests/" in rel:
        base -= 20
    return (-base, depth, rel)


@dataclass
class PackResult:
    text: str
    tokens: int
    included: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def pack(root: Path, budget: int = 8000, include=None, exclude=None, subpath: str = "", pin=None) -> PackResult:
    """Pack the repo tree and as many files as fit in ``budget`` estimated tokens.

    Files are ordered by importance (README/manifests first, shallow before deep, tests last).
    Optional *pin* paths are packed first, in the given order, when they exist.
    Files that do not fit are skipped whole and listed, never silently truncated.
    """
    root = root.resolve()
    paths = iter_files(root, include, exclude, subpath)
    path_set = set(paths)
    notes: list[str] = []
    pinned: list[str] = []
    seen_pins: set[str] = set()
    for raw in pin or []:
        rel = str(raw).replace("\\", "/").lstrip("./")
        if not rel or rel in seen_pins:
            continue
        seen_pins.add(rel)
        if rel in path_set:
            pinned.append(rel)
        else:
            notes.append(f"missing pin: {rel}")
    rest = [p for p in sorted(paths, key=priority) if p not in seen_pins]
    header = f"# Repository: {root.name}\n\n## Tree\n\n```\n{render_tree(paths)}\n```\n"
    used = estimate_tokens(header)
    sections: list[str] = []
    included: list[str] = []
    skipped: list[str] = []
    for rel in pinned + rest:
        content = read_text(root / rel)
        block = f"\n## File: {rel}\n\n```\n{content.rstrip()}\n```\n"
        cost = estimate_tokens(block)
        if used + cost <= budget:
            sections.append(block)
            included.append(rel)
            used += cost
        else:
            skipped.append(rel)
            if rel in seen_pins:
                notes.append(f"pin exceeded budget: {rel}")
    footer_parts: list[str] = []
    if notes:
        footer_parts.append("\n## Notes\n\n" + "\n".join(f"- {n}" for n in notes) + "\n")
    if skipped:
        footer_parts.append(
            f"\n## Not included (over budget): {len(skipped)} files\n\n"
            + "\n".join(f"- {s}" for s in skipped[:50])
            + "\n"
        )
    footer = "".join(footer_parts)
    if footer:
        used += estimate_tokens(footer)
    text = header + "".join(sections) + footer
    return PackResult(text=text, tokens=used, included=included, skipped=skipped)


def search(root: Path, query: str, regex: bool = False, include=None, exclude=None,
           max_results: int = 50, context: int = 0) -> list[dict]:
    """Return matching lines, optionally with a numbered window around each hit."""
    if type(context) is not int or not 0 <= context <= MAX_SEARCH_CONTEXT:
        raise RepoError(f"context must be an integer from 0 to {MAX_SEARCH_CONTEXT}")
    root = root.resolve()
    try:
        pattern = re.compile(query if regex else re.escape(query), re.IGNORECASE)
    except re.error as exc:
        raise RepoError(f"invalid regex: {exc}") from exc
    hits: list[dict] = []
    for rel in iter_files(root, include, exclude):
        lines = read_text(root / rel).splitlines()
        for lineno, line in enumerate(lines, 1):
            if pattern.search(line):
                hit = {"path": rel, "line": lineno, "text": line.strip()[:200]}
                if context:
                    first = max(1, lineno - context)
                    last = min(len(lines), lineno + context)
                    # Keep source indentation unless it would clip the original hit preview.
                    matching_text = line[:200]
                    if not matching_text.lstrip().startswith(hit["text"]):
                        matching_text = hit["text"]
                    hit["context"] = [
                        (n, matching_text if n == lineno else lines[n - 1][:200])
                        for n in range(first, last + 1)
                    ]
                hits.append(hit)
                if len(hits) >= max_results:
                    return hits
    return hits



GIT_TIMEOUT_SECONDS = 20


def _git(root: Path, args: list[str], timeout: int = GIT_TIMEOUT_SECONDS) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _is_git_repo(root: Path) -> bool:
    try:
        result = _git(root, ["rev-parse", "--is-inside-work-tree"])
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and result.stdout.strip() == "true"


def _ref_exists(root: Path, ref: str) -> bool:
    result = _git(root, ["rev-parse", "--verify", "--quiet", ref])
    return result.returncode == 0


def _resolve_changed_base(root: Path, base: str | None) -> str:
    if base:
        return base
    if _ref_exists(root, "origin/main"):
        return "origin/main"
    return "HEAD~1"


def _paths_from_status(line: str) -> str | None:
    if len(line) < 4:
        return None
    path = line[3:]
    if " -> " in path:
        path = path.split(" -> ", 1)[1]
    return path or None


def changed_files(root: Path, base: str | None = None) -> list[str]:
    """Return repo-relative paths changed on this branch vs *base*, plus uncommitted files.

    *base* defaults to ``origin/main`` when that ref exists, otherwise ``HEAD~1``.
    """
    root = root.resolve()
    if not _is_git_repo(root):
        raise RepoError("not a git repository")
    resolved = _resolve_changed_base(root, base)
    try:
        diff = _git(root, ["diff", "--name-only", f"{resolved}...HEAD"])
    except subprocess.TimeoutExpired as exc:
        raise RepoError("git timed out while listing changed files") from exc
    if diff.returncode != 0:
        detail = (diff.stderr or diff.stdout).strip() or "git diff failed"
        raise RepoError(detail)
    try:
        status = _git(root, ["status", "--porcelain", "-uall"])
    except subprocess.TimeoutExpired as exc:
        raise RepoError("git timed out while listing uncommitted files") from exc
    if status.returncode != 0:
        detail = (status.stderr or status.stdout).strip() or "git status failed"
        raise RepoError(detail)

    paths: list[str] = []
    seen: set[str] = set()
    for raw in [*diff.stdout.splitlines(), *(_paths_from_status(line) or "" for line in status.stdout.splitlines())]:
        path = raw.strip()
        if path and path not in seen:
            seen.add(path)
            paths.append(path)
    return paths
