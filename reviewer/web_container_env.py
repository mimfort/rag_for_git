"""Доступ отдельного web-контейнера к сервисам и выбранным локальным Git-клонам."""
from __future__ import annotations

import csv
import io
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from reviewer.compose_lifecycle import COMPOSE_PROJECT
from reviewer.config.branches import resolve_repo_branches
from reviewer.config.layers import resolve_policy_data, reviewer_config_root
from reviewer.config.settings import Settings
from reviewer.metrics.brief_quality.config import DEFAULT_BRIEFS_DIR
from reviewer.services.brief_provenance import GitCheckout
from reviewer.services.repo_id import normalize_repo
from reviewer.web_repo_projects import BOARD_PROJECTS_ENV, configured_board_projects

_VIEWS = "/var/lib/reviewer/clones"
_VIEWS_ENV = "REVIEWER_WEB_GIT_VIEWS"
_LOCAL = {"localhost", "127.0.0.1", "::1"}
_GATEWAY = "host.docker.internal"
_NETWORK = f"{COMPOSE_PROJECT}_default"


def _published_port(service: str, internal: int) -> str | None:
    # Только публичные поля Docker. В inspect.Config.Env могут быть credentials.
    template = '{{json .NetworkSettings.Ports}} {{if index .NetworkSettings.Networks "' + _NETWORK + '"}}ok{{end}}'
    try:
        p = subprocess.run(
            ["docker", "inspect", "--type", "container", "--format", template,
             f"{COMPOSE_PROJECT}-{service}-1"], capture_output=True, timeout=3, text=True,
        )
        ports, _, network = p.stdout.strip().rpartition(" ")
        if p.returncode or network != "ok":
            return None
        for binding in json.loads(ports).get(f"{internal}/tcp", []) or []:
            if binding["HostIp"] in _LOCAL | {"0.0.0.0", "::", ""}:
                return binding["HostPort"]
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        pass
    return None


def _endpoints(settings: Settings) -> tuple[list[str], dict[str, str]]:
    network = gateway = False

    def endpoint(host: str, port: str, service: str, default: int) -> tuple[str, str]:
        nonlocal network, gateway
        if host.lower() in _LOCAL:
            if port == _published_port(service, default):
                network = True
                return service, str(default)
            gateway = True
            return _GATEWAY, port
        if host == service:
            network = True
        return host, port

    try:
        pg = conninfo_to_dict(settings.pg_dsn)
        # libpq поддерживает список хостов; сохраняем порядок и соответствующие порты.
        hosts = (pg.get("host") or pg.get("hostaddr") or "localhost").split(",")
        ports = (pg.get("port") or "5432").split(",")
        if len(ports) == 1:
            ports *= len(hosts)
        if len(ports) != len(hosts) or any(h.startswith("/") for h in hosts):
            raise ValueError
        targets = [endpoint(h, p or "5432", "paradedb", 5432) for h, p in zip(hosts, ports, strict=True)]
        if targets != list(zip(hosts, ports, strict=True)):
            pg.pop("hostaddr", None)
            pg.update(host=",".join(h for h, _ in targets), port=",".join(p for _, p in targets))
            dsn = make_conninfo(**pg)
        else:
            dsn = settings.pg_dsn

        neo = urlsplit(settings.neo4j_uri)
        if not neo.hostname:
            raise ValueError
        host, port = endpoint(neo.hostname, str(neo.port or 7687), "neo4j", 7687)
        uri = settings.neo4j_uri
        if host != neo.hostname:
            # При локальном стеке routing discovery вернул бы localhost контейнера.
            scheme = neo.scheme.replace("neo4j", "bolt", 1)
            uri = urlunsplit((scheme, f"{host}:{port}", neo.path, neo.query, neo.fragment))
    except (ValueError, psycopg.Error):
        raise ValueError("Для веб-контейнера нужны корректные TCP-адреса PostgreSQL и Neo4j.") from None

    args = ["--network", _NETWORK] if network else []
    if gateway and sys.platform.startswith("linux"):
        args += ["--add-host", f"{_GATEWAY}:host-gateway"]
    return args, {
        "PG_DSN": dsn, "NEO4J_URI": uri, "NEO4J_USER": settings.neo4j_user,
        "NEO4J_PASSWORD": settings.neo4j_password, "WEB_ADMIN_USER": settings.web_admin_user,
        "WEB_ADMIN_PASSWORD": settings.web_admin_password, "DEFAULT_REPO": settings.default_repo,
        "REVIEWER_WEB_HOST": "0.0.0.0", "REVIEWER_WEB_PORT": "8000",
    }


def _registry(dsn: str) -> list:
    try:
        with psycopg.connect(dsn, connect_timeout=2) as conn:
            conn.execute("SET LOCAL statement_timeout = 2000")
            return conn.execute("SELECT repo, path FROM repo_clone").fetchall()
    except psycopg.Error:
        return []


def _git_path(git: GitCheckout, flag: str) -> Path | None:
    raw = git.git("rev-parse", "--path-format=absolute", flag)
    return Path(os.fsdecode(raw.rstrip(b"\n"))) if raw else None


def _bind(source: Path, destination: str) -> str:
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerow(
        ["type=bind", f"src={source}", f"dst={destination}", "readonly"]
    )
    return out.getvalue().rstrip("\n")


def _git_pointer(file: Path, prefix: bytes = b"") -> Path | None:
    if not stat.S_ISREG(file.lstat().st_mode):
        return None
    with file.open("rb") as stream:
        raw = stream.read(65536).rstrip(b"\r\n")
    if not raw.startswith(prefix) or not raw[len(prefix):]:
        return None
    return (file.parent / os.fsdecode(raw[len(prefix):])).resolve(strict=True)


def brief_worktrees(git: GitCheckout) -> list[Path]:
    """Другие рабочие деревья того же Git с доступным обычным каталогом брифов."""
    common = _git_path(git, "--git-common-dir")
    root = _git_path(git, "--show-toplevel")
    if not root or not common or common.name != ".git" or common.resolve() != common:
        return []
    listing = git.git("worktree", "list", "--porcelain", "-z") or b""
    result = []
    for row in listing.split(b"\0"):
        if not row.startswith(b"worktree "):
            continue
        tree = Path(os.fsdecode(row[9:]))
        briefs = tree / DEFAULT_BRIEFS_DIR
        if tree == root or not briefs.is_dir() or briefs.resolve() != briefs:
            continue
        dotgit = tree / ".git"
        if dotgit == common:
            result.append(tree)
            continue
        try:
            # Git records both directions. Checking the small metadata files also
            # avoids starting two Git processes per tree on every lookup.
            admin = _git_pointer(dotgit, b"gitdir: ")
            if (admin and admin.parent == common / "worktrees"
                    and _git_pointer(admin / "commondir") == common
                    and _git_pointer(admin / "gitdir") == dotgit):
                result.append(tree)
        except (OSError, ValueError):
            continue
    return sorted(result)


def _regular_brief(file: Path) -> bool:
    return file.suffix == ".md" and not file.name.startswith(".") and stat.S_ISREG(file.lstat().st_mode)


def _changed_briefs(root: Path) -> list[Path]:
    git = GitCheckout(str(root))
    git.env["GIT_ALLOW_PROTOCOL"] = ""
    result = []
    modified = git.git("diff", "--no-ext-diff", "--no-textconv", "--ignore-submodules=all",
                       "--name-only", "-z", "HEAD", "--", DEFAULT_BRIEFS_DIR)
    new = git.git("ls-files", "--others", "-z", "--", DEFAULT_BRIEFS_DIR)
    for entry in sorted(set(((modified or b"") + (new or b"")).split(b"\0"))):
        relative = Path(os.fsdecode(entry))
        if relative.parent != Path(DEFAULT_BRIEFS_DIR):
            continue
        file = root / relative
        try:
            if _regular_brief(file) and file.resolve(strict=True) == file:
                result.append(relative)
        except FileNotFoundError:
            continue
    return result


def _git_view(selected: Path, registry: list, settings: Settings, dest: str, *, explicit: bool):
    git = GitCheckout(str(selected))
    git.env["GIT_ALLOW_PROTOCOL"] = ""
    root = _git_path(git, "--show-toplevel")
    gitdir = _git_path(git, "--absolute-git-dir")
    common = _git_path(git, "--git-common-dir")
    if not root or not common or not gitdir or common.name != ".git":
        raise ValueError("Не найден рабочий Git-клон со стандартным каталогом .git.")
    if common.resolve() != common or (gitdir != common and gitdir.parent != common / "worktrees"):
        raise ValueError("Не удалось проверить расположение служебных каталогов Git.")
    # Источники bind mount всегда берутся из указанного клона. Для удалённой
    # рабочей копии из реестра явный --repo может подтвердить точный Git origin.
    worktrees = git.git("worktree", "list", "--porcelain", "-z") or b""
    known = {Path(os.fsdecode(row[9:])) for row in worktrees.split(b"\0") if row.startswith(b"worktree ")}
    if root not in known or not selected.is_relative_to(root) or (gitdir == common and common.parent != root):
        raise ValueError("Указанный каталог не является рабочим деревом этого Git-хранилища.")
    if gitdir != common and (
        _git_pointer(gitdir / "gitdir") != root / ".git"
        or _git_pointer(root / ".git", b"gitdir: ") != gitdir
    ):
        raise ValueError("Рабочее дерево не соответствует служебной записи Git.")
    git = GitCheckout(str(root))
    git.env["GIT_ALLOW_PROTOCOL"] = ""
    origin = git.detected_repo()
    repos = {
        repo for repo, path in registry if (not origin or origin == repo) and (
            Path(path) in known or (explicit and origin == repo and not Path(path).exists())
        )
    }
    if len(repos) != 1:
        raise ValueError("Клон должен однозначно соответствовать репозиторию, зарегистрированному reviewer index.")
    repo = normalize_repo(repos.pop())
    branches = resolve_repo_branches(repo, settings=settings)
    refs = [f"refs/{prefix}/{branch}" for branch in branches.index
            for prefix in ("heads", "remotes/origin")]
    sha = next((oid for ref in [*refs, "HEAD"] if (oid := git.commit(ref))), None)
    if not sha:
        raise ValueError("Не удалось прочитать Git-снимок репозитория.")
    policy, _ = resolve_policy_data(repo, sha, lambda rev: (
        git.git("show", f"{rev}:.review.yml") or b"").decode("utf-8"))
    board = policy.get("task_board") or {}
    project = board.get("project") if isinstance(board, dict) else None

    mounts = []
    def mount(path: Path, relative: str, *, directory: bool = False):
        if path.resolve(strict=True) != path or not (path.is_dir() if directory else path.is_file()):
            raise ValueError("Подключаемые Git-данные должны быть обычными файлами и каталогами.")
        mounts.extend(["--mount", _bind(path, f"{dest}/{relative}")])

    mount(common / "objects", ".git/objects", directory=True)
    mount(common / "refs", ".git/refs", directory=True)
    mount(gitdir / "HEAD", ".git/HEAD")
    for name in ("packed-refs", "shallow"):
        if (common / name).exists():
            mount(common / name, ".git/" + name)

    directory = root / DEFAULT_BRIEFS_DIR
    if directory.is_dir() and directory.resolve() == directory:
        files = list(directory.iterdir())
        def folder_entry(file: Path) -> bool:
            metadata = file.lstat()
            return stat.S_ISREG(metadata.st_mode) and (
                _regular_brief(file) or file.name == ".DS_Store"
                or (file.name == ".gitkeep" and metadata.st_size == 0)
            )
        if all(folder_entry(file) for file in files):
            # Bind каталога переживает атомарное сохранение существующего брифа
            # и показывает новые брифы без пересоздания контейнера.
            mount(directory, DEFAULT_BRIEFS_DIR, directory=True)
        else:
            # Каталог смешанного назначения (напр., есть .env или symlink).
            # Коммиты уже видны в Git; подключаем только изменённые обычные брифы.
            for relative in _changed_briefs(root):
                mount(root / relative, relative.as_posix())
    fmt = (git.git("rev-parse", "--show-object-format") or b"sha1").strip().decode("ascii")
    view = {"root": dest, "branches": branches.index, "project": project, "object_format": fmt}
    extra_roots = []
    for tree in brief_worktrees(git):
        changed = _changed_briefs(tree)
        if changed:
            prefix = f"worktrees/{len(extra_roots)}"
            for relative in changed:
                mount(tree / relative, f"{prefix}/{relative.as_posix()}")
            extra_roots.append(f"{dest}/{prefix}")
    if extra_roots:
        view["brief_roots"] = extra_roots
    return repo, view, mounts


def container_runtime(settings: Settings, repo_paths: tuple[Path, ...] = ()) -> tuple[list[str], dict[str, str]]:
    """Docker create args и белый список env; значения credentials остаются вне argv."""
    args, env = _endpoints(settings)
    views = {}
    selected = list(dict.fromkeys(Path(path).resolve() for path in (repo_paths or (Path.cwd(),))))
    needs_registry = (repo_paths or (reviewer_config_root() / "repos").is_dir()
                      or _git_path(GitCheckout(str(selected[0])), "--show-toplevel"))
    registry = _registry(settings.pg_dsn) if needs_registry else []
    env[BOARD_PROJECTS_ENV] = json.dumps(configured_board_projects([repo for repo, _ in registry]), sort_keys=True)
    for path in selected:
        try:
            repo, view, mounts = _git_view(path, registry, settings, f"{_VIEWS}/{len(views)}",
                                           explicit=bool(repo_paths))
        except (OSError, ValueError) as exc:
            if repo_paths:
                if isinstance(exc, ValueError):
                    raise
                raise ValueError("Не удалось прочитать Git-данные выбранного клона.") from None
            continue
        if repo in views:
            raise ValueError("Выберите одно рабочее дерево для каждого репозитория.")
        views[repo] = view
        args.extend(mounts)
    env[_VIEWS_ENV] = json.dumps(views, ensure_ascii=True)
    return args, env


def container_views() -> dict | None:
    raw = os.getenv(_VIEWS_ENV)
    if raw is None:
        return None
    data = json.loads(raw)
    if not isinstance(data, dict) or not all(
        isinstance(view, dict) and isinstance(view.get("root"), str)
        and re.fullmatch(rf"{_VIEWS}/[0-9]+", view["root"])
        and isinstance(view.get("brief_roots", []), list)
        and all(isinstance(path, str) and re.fullmatch(re.escape(view["root"]) + r"/worktrees/[0-9]+", path)
                for path in view.get("brief_roots", []))
        for view in data.values()
    ):
        raise ValueError("Некорректная конфигурация подключённых репозиториев.")
    return data


def prepare_git_views() -> None:
    """SHA-256 Git требует собственного формата в локальном .git/config."""
    for view in (container_views() or {}).values():
        if view["object_format"] == "sha256":
            directory = Path(view["root"])
            (directory / ".git/config").write_text(
                "[core]\n\trepositoryformatversion = 1\n[extensions]\n\tobjectFormat = sha256\n"
            )
