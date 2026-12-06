"""Белый список окружения контейнера и доступ только к Git выбранного клона."""
from __future__ import annotations

import csv
import json
import subprocess
from pathlib import Path

import pytest
from psycopg.conninfo import conninfo_to_dict

from reviewer import web_container_env as runtime
from reviewer.config.settings import Settings
from reviewer.metrics.brief_quality.config import DEFAULT_BRIEFS_DIR


def _git(root, *args):
    return subprocess.check_output(
        ["git", "-c", "user.name=Tester", "-c", "user.email=t@example.org",
         "-C", str(root), *args], text=True,
    ).strip()


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(runtime, "_published_port", lambda *args: None)
    root = tmp_path / "project"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "remote", "add", "origin", "https://github.com/team/repo.git")
    (root / ".review.yml").write_text("task_board: {project: PRI, type: jira}")
    (root / "app.py").write_text("print(1)")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "source")
    linked = tmp_path / "checkout, 2"
    _git(root, "worktree", "add", "-q", "--detach", str(linked), "main")
    for tree in (root, linked):
        (tree / ".env").write_text("PRIVATE")
    directory = linked / DEFAULT_BRIEFS_DIR
    directory.mkdir(parents=True)
    (directory / "PRI-4.md").write_text("Локальная запись")
    (directory / ".env").write_text("PRIVATE")
    (directory / "bad.md").symlink_to(root / ".env")
    monkeypatch.setattr(runtime, "_registry", lambda _: [
        ("other/repo", str(tmp_path)), ("team/repo", str(root))])
    return root, linked


def _mounts(args):
    result = {}
    for i, key in enumerate(args):
        if key == "--mount":
            fields = next(csv.reader([args[i + 1]]))
            assert fields[0] == "type=bind" and fields[3] == "readonly"
            result[fields[2].removeprefix("dst=")] = Path(fields[1].removeprefix("src="))
    return result


def test_linked_worktree_mounts_are_narrow_read_only_and_registered(checkout, monkeypatch):
    root, linked = checkout
    monkeypatch.chdir(linked / "docs")
    args, env = runtime.container_runtime(Settings(_env_file=None, voyage_api_key="not-exported"))
    dst = "/var/lib/reviewer/clones/0"
    assert json.loads(env["REVIEWER_WEB_GIT_VIEWS"]) == {
        "team/repo": {"root": dst, "branches": ["main"], "project": "PRI", "object_format": "sha1"},
    }
    sources = _mounts(args)
    assert sources[dst + "/.git/objects"] == root / ".git/objects"
    assert sources[dst + "/.git/refs"] == root / ".git/refs"
    assert sources[dst + "/.git/HEAD"].parent.parent == root / ".git/worktrees"
    assert sources[dst + "/" + DEFAULT_BRIEFS_DIR + "/PRI-4.md"] == linked / DEFAULT_BRIEFS_DIR / "PRI-4.md"
    assert len(sources) == 4
    assert "VOYAGE_API_KEY" not in env and "not-exported" not in json.dumps([env, args])
    assert root not in sources.values() and linked not in sources.values()


def test_only_dedicated_briefs_folder_is_shared_live(checkout):
    root, linked = checkout
    directory = linked / DEFAULT_BRIEFS_DIR
    (directory / ".env").unlink()
    (directory / "bad.md").unlink()
    (directory / ".DS_Store").write_bytes(b"")
    (directory / ".gitkeep").touch()
    args, _ = runtime.container_runtime(Settings(_env_file=None), (linked,))
    sources = _mounts(args)
    assert sources["/var/lib/reviewer/clones/0/" + DEFAULT_BRIEFS_DIR] == directory
    assert (root / ".env") not in sources.values() and linked not in sources.values()


def test_symlink_to_external_objects_refused(checkout, tmp_path):
    root, linked = checkout
    objects = root / ".git/objects"
    storage = tmp_path / "objects"
    objects.rename(storage)
    objects.symlink_to(storage, target_is_directory=True)
    with pytest.raises(ValueError, match="обычными файлами"):
        runtime.container_runtime(Settings(_env_file=None), (linked,))


def test_explicit_foreign_and_unregistered_paths_cannot_be_mounted(checkout, monkeypatch):
    root, linked = checkout
    monkeypatch.setattr(runtime, "_registry", lambda _: [("x/y", str(root)), ("team/repo", "/etc")])
    s = Settings(_env_file=None)
    with pytest.raises(ValueError, match="зарегистрированному"):
        runtime.container_runtime(s, (linked,))
    monkeypatch.chdir(linked)
    args, env = runtime.container_runtime(s)
    assert _mounts(args) == {} and json.loads(env["REVIEWER_WEB_GIT_VIEWS"]) == {}


def test_only_configured_endpoints_get_compose_aliases(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(runtime, "_published_port", lambda service, _: {"paradedb": "5439", "neo4j": "7688"}[service])
    s = Settings(_env_file=None, pg_dsn="postgresql://test:private%21@localhost:5439/db?sslmode=disable",
                 neo4j_uri="neo4j://127.0.0.1:7688", neo4j_password="graph-pass",
                 web_admin_user="u", web_admin_password="panel-pass")
    args, env = runtime.container_runtime(s)
    assert args == ["--network", "rag-reviewer_default"]
    assert conninfo_to_dict(env["PG_DSN"]) == {
        "user": "test", "password": "private!", "host": "paradedb", "port": "5432",
        "dbname": "db", "sslmode": "disable",
    }
    assert env["NEO4J_URI"] == "bolt://neo4j:7687"
    assert env["NEO4J_PASSWORD"] == "graph-pass" and env["WEB_ADMIN_PASSWORD"] == "panel-pass"
    assert all(value not in repr(args) for value in ("private", "graph-pass", "panel-pass"))

    s.pg_dsn = "postgresql://u:p@db.internal:5444/elsewhere"
    s.neo4j_uri = "bolt+s://graph.internal:9999"
    args, env = runtime.container_runtime(s)
    assert args == [] and env["PG_DSN"] == s.pg_dsn and env["NEO4J_URI"] == s.neo4j_uri


def test_host_gateway_for_custom_local_port_and_clean_install(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(runtime.sys, "platform", "linux")
    monkeypatch.setattr(runtime, "_published_port", lambda *_: None)
    monkeypatch.setattr(runtime, "_registry", lambda *_: pytest.fail("каталог вне клона не требует БД"))
    args, env = runtime.container_runtime(Settings(_env_file=None))
    assert args == ["--add-host", "host.docker.internal:host-gateway"]
    assert conninfo_to_dict(env["PG_DSN"])["host"] == "host.docker.internal"
    assert env["NEO4J_URI"] == "bolt://host.docker.internal:7687"


def test_invalid_dsn_redacts_password(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError) as error:
        runtime.container_runtime(Settings(_env_file=None, pg_dsn="invalid PRIVATE-DSN"))
    assert "PRIVATE-DSN" not in str(error.value)


def test_sibling_worktree_contributes_only_uncommitted_regular_briefs(checkout, monkeypatch):
    root, linked = checkout
    folder = linked / DEFAULT_BRIEFS_DIR
    (folder / "archived.md").write_text("already committed")
    _git(linked, "add", str(folder / "archived.md"))
    _git(linked, "commit", "-qm", "archived")
    (linked / ".gitignore").write_text("*.md\n")
    args, env = runtime.container_runtime(Settings(_env_file=None), (root,))
    view = json.loads(env["REVIEWER_WEB_GIT_VIEWS"])["team/repo"]
    destination, = view["brief_roots"]
    sibling_files = {dst: src for dst, src in _mounts(args).items() if dst.startswith(destination)}
    assert sibling_files == {f"{destination}/{DEFAULT_BRIEFS_DIR}/PRI-4.md": folder / "PRI-4.md"}
    monkeypatch.setenv("REVIEWER_WEB_GIT_VIEWS", json.dumps({"team/repo": view}))
    assert runtime.container_views()["team/repo"]["brief_roots"] == [destination]
    view["brief_roots"] = ["/etc"]
    monkeypatch.setenv("REVIEWER_WEB_GIT_VIEWS", json.dumps({"team/repo": view}))
    with pytest.raises(ValueError):
        runtime.container_views()


def test_stale_registration_accepts_only_explicit_same_origin(checkout, monkeypatch, tmp_path):
    root, _ = checkout
    monkeypatch.setattr(runtime, "_registry", lambda _: [("team/repo", str(tmp_path / "removed"))])
    settings = Settings(_env_file=None)
    _, env = runtime.container_runtime(settings, (root,))
    assert set(json.loads(env["REVIEWER_WEB_GIT_VIEWS"])) == {"team/repo"}
    monkeypatch.chdir(root)
    _, env = runtime.container_runtime(settings)
    assert json.loads(env["REVIEWER_WEB_GIT_VIEWS"]) == {}
    _git(root, "remote", "set-url", "origin", "https://github.com/other/repo.git")
    with pytest.raises(ValueError, match="зарегистрированному"):
        runtime.container_runtime(settings, (root,))


def test_configured_board_projects_follow_registry_outside_checkout(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "rag-reviewer" / "repos" / "team"
    folder.mkdir(parents=True)
    (folder / "repo.yml").write_text("task_board: {type: jira, project: PRI}\n")
    (folder / "other.yml").write_text("task_board: {type: jira, project: UNREGISTERED}\n")
    monkeypatch.setattr(runtime, "_registry", lambda _: [("team/repo", "/removed")])
    monkeypatch.setattr(runtime, "_published_port", lambda *_: None)
    _, env = runtime.container_runtime(Settings(_env_file=None))
    assert json.loads(env["REVIEWER_WEB_BOARD_PROJECTS"]) == {"team/repo": "PRI"}
    assert json.loads(env["REVIEWER_WEB_GIT_VIEWS"]) == {}


def test_sibling_worktree_requires_its_reciprocal_git_pointer(checkout):
    root, linked = checkout
    git = runtime.GitCheckout(str(root))
    assert linked in runtime.brief_worktrees(git)
    (linked / ".git").write_text(f"gitdir: {root / '.git'}\n")
    assert linked not in runtime.brief_worktrees(git)
