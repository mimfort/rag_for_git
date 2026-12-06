"""Локальные брифы solve-task и фрагменты кода из записанного Git-снимка."""
from __future__ import annotations

import hashlib
import os
import re
import stat
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException

from reviewer.config.branches import resolve_repo_branches
from reviewer.config.committed import POLICY_FILE, validate_clone
from reviewer.config.layers import resolve_policy_data
from reviewer.config.settings import Settings
from reviewer.metrics.brief_quality import briefs
from reviewer.metrics.brief_quality.config import DEFAULT
from reviewer.services import brief_provenance as provenance
from reviewer.services.brief_quality import _brief_name_pattern, _snapshot_brief_paths

_MAX_BRIEF = 512 * 1024
_MAX_SOURCE = 2 * 1024 * 1024
_CONTEXT_LINES = 5


def _checkout(root: str) -> provenance.GitCheckout:
    git = provenance.GitCheckout(root)
    git.env["GIT_ALLOW_PROTOCOL"] = ""
    return git


@dataclass
class ProjectClone:
    repo: str
    project: str
    git: provenance.GitCheckout
    roots: tuple[Path, ...]
    snapshots: tuple[str, ...]


def project_clone(repo: str, registered: str, settings: Settings) -> ProjectClone | None:
    from reviewer.web_container_env import container_views

    views = container_views()
    if views is None:
        root = validate_clone(registered, repo)
        if not root:
            return None
        branches = resolve_repo_branches(repo, settings=settings).index
    else:
        if repo not in views:
            return None
        root = views[repo]["root"]
        branches = views[repo]["branches"]
    git = _checkout(root)
    refs = [
        f"refs/{prefix}/{branch}" for branch in branches
        for prefix in ("heads", "remotes/origin")
    ]
    snapshots = tuple(dict.fromkeys(sha for ref in [*refs, "HEAD"] if (sha := git.commit(ref))))
    if not snapshots:
        return None

    if views is not None:
        project = views[repo].get("project")
        if not isinstance(project, str) or not project.strip():
            return None
        return ProjectClone(repo, project, git, (Path(root),), snapshots)

    def policy(sha: str) -> str | None:
        raw = git.git("show", f"{sha}:{POLICY_FILE}")
        return raw.decode("utf-8") if raw else None

    data, _ = resolve_policy_data(repo, snapshots[0], policy)
    board = data.get("task_board")
    if (not isinstance(board, dict) or not isinstance(board.get("project"), str)
        or not board["project"].strip()):
        return None

    # 'serve' из linked worktree видит только своё рабочее дерево и зарегистрированный
    # клон. Совпадения remote недостаточно: проверяем общее хранилище объектов Git.
    roots = (Path(root),)
    cwd = _checkout(os.getcwd())
    common_dir = ("rev-parse", "--path-format=absolute", "--git-common-dir")
    if (shared := git.git(*common_dir)) and shared == cwd.git(*common_dir):
        working = cwd.git("rev-parse", "--show-toplevel")
        if working and (worktree := Path(os.fsdecode(working.rstrip(b"\n")))) != roots[0]:
            roots = (worktree, *roots)
    return ProjectClone(repo, board["project"], git, roots, snapshots)


def _working_brief(root: Path, matches) -> tuple[str, bytes] | None:
    # Не разыменовываем symlink ни в одном компоненте пути, в том числе при
    # переименовании каталога между выбором имени и чтением файла.
    if not getattr(os, "O_NOFOLLOW", 0) or os.open not in os.supports_dir_fd:
        directory = root / DEFAULT.briefs_dir
        try:
            if directory.resolve(strict=True) != directory:
                return None
            candidates = (p for p in directory.iterdir() if matches(p.name)
                          and stat.S_ISREG(p.lstat().st_mode))
            path = max(candidates, default=None)
            if path:
                expected = path.lstat()
                with path.open("rb") as stream:
                    if (path.resolve(strict=True) == path
                        and os.path.samestat(expected, os.fstat(stream.fileno()))):
                        return path.name, stream.read(_MAX_BRIEF + 1)
        except FileNotFoundError:
            pass
        return None
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        try:
            fd = os.open(root, flags)
            stack.callback(os.close, fd)
            for part in Path(DEFAULT.briefs_dir).parts:
                fd = os.open(part, flags, dir_fd=fd)
                stack.callback(os.close, fd)
            names = (name for name in os.listdir(fd) if matches(name)
                     and stat.S_ISREG(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode))
            name = max(names, default=None)
            if name is None:
                return None
            file = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            with os.fdopen(file, "rb") as stream:
                if stat.S_ISREG(os.fstat(file).st_mode):
                    return name, stream.read(_MAX_BRIEF + 1)
        except FileNotFoundError:
            pass
    return None


def _small_blob(git: provenance.GitCheckout, blob: str, limit: int) -> bool:
    size = git.git("cat-file", "-s", blob)
    return size is not None and size.strip().isdigit() and int(size) <= limit


def saved_brief(clone: ProjectClone, keys: list[str]) -> tuple[str, str] | None:
    patterns = [_brief_name_pattern(k) for k in keys if k]
    def matches(name: str) -> bool:
        return name.endswith(".md") and any(pattern.search(name) for pattern in patterns)

    # Имена датированы. При совпадении имени сохранённая рабочая копия
    # приоритетнее архивной, а при равенстве рабочих копий — каталог запуска.
    name, raw = "", None
    for root in clone.roots:
        try:
            local = _working_brief(root, matches)
        except (NotADirectoryError, PermissionError):
            local = None
        if local and local[0] > name:
            name, raw = local
    for sha in clone.snapshots:
        paths = _snapshot_brief_paths(clone.git, sha, DEFAULT)
        path = max((p for p in paths if matches(p.name)), default=None)
        if path is not None and path.name > name:
            name = path.name
            blob = clone.git.blob(sha, path.as_posix())
            if not blob or not _small_blob(clone.git, blob, _MAX_BRIEF):
                raise OSError("Бриф недоступен для чтения")
            raw = clone.git.git("cat-file", "blob", blob)
    if not name:
        return None
    if not raw or len(raw) > _MAX_BRIEF or b"\0" in raw:
        raise OSError("Бриф пуст, слишком велик или записан не в текстовом формате")
    return f"{DEFAULT.briefs_dir}/{name}", raw.decode("utf-8")


def _citations(text: str):
    """Файлы и пояснения старого Markdown тоже видны, даже без номера строки."""
    for section, header in (("code", briefs.RELEVANT_HEADER), ("test_exemplars", briefs.TEST_HEADER)):
        for row in briefs._section_body(text, header):
            if not row.startswith("- "):
                continue
            try:
                path, line = briefs._parse_rendered_citation(row)
                fence = briefs._RENDERED_OPENING_RE.match(row)[1]
                reason = row.partition(f"{fence} — ")[2]
            except ValueError:
                body = briefs._ROLE_PREFIX_RE.sub("", row[2:], count=1)
                match = re.match(r"`([^`]+)`(.*)|([^\s]+)(.*)", body)
                if not match:
                    continue
                token, reason = ((match[1], match[2]) if match[1] else (match[3], match[4]))
                label, sep, coordinate = token.partition(":")
                path = briefs._leading_path(label)
                if not path or not provenance._safe_path(path):
                    continue
                number = re.fullmatch(r"([1-9][0-9]{0,8})(?:-([1-9][0-9]{0,8}))?", coordinate)
                line = (int(number[1]) if sep and number
                        and (not number[2] or int(number[1]) <= int(number[2])) else None)
                reason = reason.lstrip(" —-")
            yield section, path, line, reason


def empty_brief(status: str, reason: str) -> dict:
    return {"status": status, "reason": reason, "text": None, "path": None,
            "revision": None, "revision_kind": None, "version": None, "citations": []}


def _regular_blob(git: provenance.GitCheckout, sha: str, path: str) -> str | None:
    if not provenance._safe_path(path):
        return None
    entry = git.git("ls-tree", "-z", sha, "--", path)
    if entry:
        fields = entry.partition(b"\t")[0].split()
        if len(fields) == 3 and fields[0] in (b"100644", b"100755") and fields[1] == b"blob":
            return fields[2].decode("ascii")
    return None


def _brief_snapshot(clone: ProjectClone, path: str, content: bytes) -> str | None:
    """Коммит сохранения именно этих байтов брифа в истории отслеживаемой ветки."""
    for tip in clone.snapshots:
        blob = _regular_blob(clone.git, tip, path)
        if not blob or not _small_blob(clone.git, blob, _MAX_BRIEF):
            continue
        if clone.git.git("cat-file", "blob", blob) != content:
            continue
        result = clone.git.git("log", "-1", "--format=%H", tip, "--", path)
        sha = result.strip().decode("ascii") if result else None
        if sha and _regular_blob(clone.git, sha, path) == blob:
            return sha
    return None


def _source_lines(git: provenance.GitCheckout, sha: str, path: str,
                  expected_blob: str | None) -> list[bytes]:
    blob = _regular_blob(git, sha, path)
    if not blob or (expected_blob is not None and blob != expected_blob):
        return []
    if not _small_blob(git, blob, _MAX_SOURCE):
        return []
    return git.lines(blob) or []


def read_brief(clone: ProjectClone, keys: list[str], citation_id: int | None = None,
               version: str | None = None) -> dict:
    try:
        saved = saved_brief(clone, keys)
    except (OSError, UnicodeError):
        saved = None
        brief = empty_brief("unavailable", "Не удалось прочитать сохранённый бриф.")
    else:
        brief = empty_brief("missing", "Для задачи не найден сохранённый бриф.")
    if saved is None:
        if citation_id is not None:
            raise HTTPException(404, brief["reason"])
        return brief
    path, text = saved
    revision = revision_kind = reason = None
    try:
        metadata, anchors = provenance.read_provenance(text)
    except ValueError as exc:
        metadata, anchors = {}, []
        if str(exc) == "legacy_brief":
            revision = _brief_snapshot(clone, path, text.encode("utf-8"))
            if revision:
                revision_kind = "brief_snapshot"
                reason = ("В брифе не записана ревизия исходного кода. "
                          "Доступен код на момент сохранения этой копии брифа в Git.")
            else:
                reason = "В брифе не записана ревизия исходного кода."
        else:
            reason = "Не удалось подтвердить привязку брифа к ревизии."
    else:
        revision = metadata["indexed_sha"]
        if metadata["repo"] != clone.repo:
            reason = "Бриф привязан к другому репозиторию."
        elif clone.git.commit(revision) != revision:
            reason = "Записанная ревизия недоступна в локальном клоне."
        else:
            revision_kind = "verified"

    fingerprint = hashlib.sha256(f"{path}\0{revision}\0{text}".encode()).hexdigest()
    if citation_id is not None and version != fingerprint:
        raise HTTPException(409, "Версия брифа изменилась. Откройте карточку заново.")

    verified = set(anchors)
    rows, counts = [], {}
    for idx, (section, file, line, purpose) in enumerate(_citations(text)):
        if citation_id is not None and idx != citation_id:
            continue
        eligible = revision_kind == "brief_snapshot" or (
            revision_kind == "verified" and (section, file, line) in verified)
        if line and eligible and file not in counts:
            expected = metadata["blobs"].get(file, "") if revision_kind == "verified" else None
            lines = _source_lines(clone.git, revision, file, expected)
            counts[file] = len(lines)
        available = bool(eligible and line and line <= counts.get(file, 0))
        if citation_id is not None:
            if not available:
                message = "В выбранной ревизии нет точной привязки к файлу и строке."
                raise HTTPException(404, reason if not revision_kind and reason else message)
            start = max(1, line - _CONTEXT_LINES)
            return {"revision": revision, "revision_kind": revision_kind, "path": file,
                    "line": line, "start_line": start,
                    "lines": [s.decode("utf-8", "replace")
                              for s in lines[start - 1:line + _CONTEXT_LINES]]}
        rows.append({"id": idx, "section": section, "path": file, "line": line,
                     "reason": purpose, "available": available})
    if citation_id is not None:
        raise HTTPException(404, "Привязка не найдена в этом брифе.")
    visible = "\n".join(row for row in text.splitlines()
                        if not row.startswith(provenance._MARKER) and row != briefs.VERIFIED_CITATIONS_MARKER)
    return {"status": "available", "path": path, "text": visible, "version": fingerprint,
            "revision": revision, "revision_kind": revision_kind, "citations": rows, "reason": reason}
