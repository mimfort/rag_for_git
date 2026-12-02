"""Bounded lexical snippets from a local worktree when the reviewer index is down."""
from __future__ import annotations

import os
import stat
import subprocess
from bisect import insort
from collections.abc import Mapping, Sequence
from pathlib import Path

import yaml

from reviewer.index.pathfilter import is_ignored

_MAX_CANDIDATES = 20
_MAX_FILES = 5
_MAX_SCANNED_FILES = 4096
_MAX_SCAN_BYTES = 16 * 1024 * 1024
_MAX_FILE_BYTES = 128 * 1024
_MAX_MATCHES = 3
_MAX_LINE_CHARS = 500


def _read_text(path: Path, limit: int) -> tuple[str | None, int]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            return None, 0
        if info.st_size > limit:
            return None, limit + 1
        data = stream.read(limit + 1)
    if len(data) > limit or b"\0" in data:
        return None, len(data)
    try:
        return data.decode("utf-8"), len(data)
    except UnicodeDecodeError:
        return None, len(data)


def _ignore_patterns(root: Path) -> list[str]:
    path = root / ".review.yml"
    if path.is_symlink():
        raise ValueError(".review.yml должен быть обычным файлом")
    if not path.exists():
        return []
    raw, _ = _read_text(path, _MAX_FILE_BYTES)
    if raw is None:
        raise ValueError("не удалось прочитать .review.yml")
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise ValueError("не удалось разобрать .review.yml") from exc
    if data is None:
        return []
    paths = data.get("paths") if isinstance(data, Mapping) else data
    if paths is None:
        return []
    patterns = paths.get("ignore", []) if isinstance(paths, Mapping) else None
    if not isinstance(patterns, list) or not all(isinstance(item, str) for item in patterns):
        raise ValueError("paths.ignore должен быть списком строк")
    return patterns


def _working_paths(root: Path) -> list[str]:
    result = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        capture_output=True, check=True, timeout=5,
    )
    return sorted({os.fsdecode(path) for path in result.stdout.split(b"\0") if path})


def _anchors(source: str, terms: Sequence[str], *, exact_path: bool) -> tuple[int, list[dict]]:
    if not source:
        return len(terms) + 1, []
    lines = [line.removesuffix("\r") for line in source.removesuffix("\n").split("\n")]
    matched = []
    rank = len(terms) + 1
    for index, line in enumerate(lines):
        text = line.casefold()
        for priority, term in enumerate(terms, 1):
            if term in text:
                rank = min(rank, priority)
                if len(matched) < _MAX_MATCHES:
                    matched.append(index)
                break
    if exact_path and not matched and lines:
        matched.append(0)
    positions = sorted({number for index in matched
                        for number in range(max(0, index - 1), min(len(lines), index + 2))})
    visible = [{"line": n + 1, "text": lines[n]} for n in positions if len(lines[n]) <= _MAX_LINE_CHARS]
    return (0 if exact_path else rank), visible


def search_local_context(root: Path, terms: Sequence[str]) -> dict:
    """Return line-numbered snippets from allowed, regular files in the working tree."""
    normalized = list(dict.fromkeys(term.strip() for term in terms if term.strip()))
    if not normalized or len(normalized) > 3 or any(len(term) > 256 for term in normalized):
        raise ValueError("укажите от одного до трёх поисковых выражений длиной до 256 символов")
    terms_folded = [term.casefold() for term in normalized]
    exact_paths = {term.removeprefix("./") for term in normalized}

    root = root.resolve(strict=True)
    ignore = _ignore_patterns(root)
    paths = [path for path in _working_paths(root)
             if "\n" not in path and "\r" not in path and not is_ignored(path, ignore)]
    paths.sort(key=lambda path: (path not in exact_paths, path))
    selected = []
    remaining = _MAX_SCAN_BYTES
    truncated = len(paths) > _MAX_SCANNED_FILES
    for relative in paths[:_MAX_SCANNED_FILES]:
        if remaining <= 0:
            truncated = True
            break
        path = root / relative
        try:
            if path.resolve(strict=True) != path or not path.is_file():
                continue
            limit = min(_MAX_FILE_BYTES, remaining)
            source, size = _read_text(path, limit)
        except (OSError, RuntimeError):
            continue
        truncated |= size > limit
        remaining -= min(size, limit)
        if source is None:
            continue
        rank, lines = _anchors(source, terms_folded, exact_path=relative in exact_paths)
        if lines:
            insort(selected, (rank, relative, lines), key=lambda item: (item[0], item[1]))
            if len(selected) > _MAX_CANDIDATES:
                selected.pop()
                truncated = True
    return {
        "source": "working_tree",
        "mode": "lexical",
        "candidate_count": len(selected),
        "truncated": truncated,
        "files": [{"path": path, "lines": lines} for _, path, lines in selected[:_MAX_FILES]],
    }
