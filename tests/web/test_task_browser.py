"""API задач: идентичность карточки и чтение только кода её записанной ревизии."""
from __future__ import annotations

import subprocess
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from reviewer.config.settings import Settings
from reviewer.metrics.brief_quality.config import DEFAULT
from reviewer.services.brief_provenance import GitCheckout, capture
from reviewer.web import task_browser
from reviewer.web.task_briefs import project_clone

_REPO = "team/example"
_TASK = ("ID-11", ["PRI-10"], "Проверить ревизию", "Открыта", "PRI", None, "Цель")
_KEY = "/api/tasks/PRI-10"
_BODY = """# Бриф

## Relevant code
<!-- reviewer:verified-citations -->
- `example.py:2` — Где вычисляется результат.
- `removed.py:1` — Устаревший путь.

## Test exemplars
<!-- reviewer:verified-citations -->
- `test.py:1` — Пример теста.
"""


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-c", "user.name=Tester", "-c", "user.email=t@example.org",
         "-C", str(root), *args], text=True,
    ).strip()


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "home"))
    root = tmp_path / "clone"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "remote", "add", "origin", f"https://github.com/{_REPO}.git")
    (root / ".review.yml").write_text("task_board: {project: PRI, type: jira}")
    (root / "example.py").write_text("first\nold source\nlast\n")
    (root / "test.py").write_text("test\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "source")
    sha = git(root, "rev-parse", "HEAD")
    result, body = capture(GitCheckout(str(root)), _BODY, repo=_REPO, branch="main",
                           indexed_sha=sha)
    assert result["status"] == "captured"
    directory = root / DEFAULT.briefs_dir
    directory.mkdir(parents=True)
    file = directory / "2026-01-01-PRI-10-demo.md"
    file.write_text(body)
    (root / "example.py").write_text("new revision\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "brief and later source")
    return root, file, sha


@pytest.fixture
def client(checkout, monkeypatch):
    root, _, _ = checkout

    def rows(history, query, args=None):
        if "FROM repo_clone" in query:
            return [(_REPO, str(root))]
        if args is None:
            return []
        if "GROUP BY project, lower(name)" in query:
            return [(_TASK[4], k.lower(), _TASK[0]) for k in [_TASK[0], *_TASK[1]]]
        if "AS names(name)" in query:
            return [(k,) for k in [_TASK[0], *_TASK[1]]]
        if args.get("project") not in (None, _TASK[4]):
            return []
        return [_TASK] if args.get("key") in (*_TASK[1], _TASK[0]) else [(*_TASK[:6], 1, "index")]

    monkeypatch.setattr(task_browser, "_rows", rows)
    app = FastAPI()
    app.include_router(task_browser.make_task_router(Mock(), Settings(_env_file=None)))
    return TestClient(app)


def test_card_and_citation_match_indexed_sha_and_alias(client, checkout):
    root, _, sha = checkout
    result = client.get(_KEY, params={"project": "PRI"}).json()
    assert result["task"]["key"] == "ID-11"
    assert result["repo"] == _REPO
    brief = result["brief"]
    assert brief["status"] == "available" and brief["revision"] == sha
    assert "brief-provenance" not in brief["text"] and "Бриф" in brief["text"]
    assert [c["available"] for c in brief["citations"]] == [True, False, True]
    assert brief["citations"][0]["reason"] == "Где вычисляется результат."
    params = {"project": "PRI", "repo": _REPO, "version": brief["version"]}
    (root / "example.py").write_text("unsaved source\n")
    source = client.get("/api/tasks/ID-11/citations/0", params=params)
    assert source.status_code == 200 and source.json() == {
        "path": "example.py", "line": 2, "revision": sha, "revision_kind": "verified", "start_line": 1,
        "lines": ["first", "old source", "last"],
    }
    assert client.get(_KEY + "/citations/1", params=params).status_code == 404
    assert client.get(_KEY + "/citations/11", params=params).status_code == 404
    assert client.get(_KEY, params={"project": "TES"}).status_code == 404
    assert client.get(_KEY, params={"project": "PRI", "repo": str(root)}).status_code == 404
    assert client.get(_KEY).status_code == 422


def test_change_of_saved_brief_invalidates_open_anchor(client, checkout):
    _, file, _ = checkout
    params = {"project": "PRI", "repo": _REPO}
    original = client.get(_KEY, params=params).json()["brief"]
    file.write_text(file.read_text().replace("example.py:2", "example.py:1"))
    changed = client.get(_KEY, params=params).json()["brief"]
    assert changed["status"] == "available" and changed["reason"]
    assert not any(c["available"] for c in changed["citations"])
    assert client.get(_KEY + "/citations/0", params={**params, "version": original["version"]}).status_code == 409


def test_recorded_revision_unavailable_never_substitutes_another_commit(client, checkout):
    root, file, sha = checkout
    missing = "f" * len(sha)
    file.write_text(file.read_text().replace(sha, missing))
    git(root, "add", ".")
    git(root, "commit", "-qm", "record unavailable revision")
    brief = client.get(_KEY, params={"project": "PRI"}).json()["brief"]
    assert brief["status"] == "available" and "ревизия недоступна" in brief["reason"]
    assert brief["revision"] == missing and brief["revision_kind"] is None
    assert not any(c["available"] for c in brief["citations"])


def test_legacy_and_missing_coordinates(client, checkout):
    _, file, _ = checkout
    file.write_text("## Relevant code\n- `foo.py` — Файл без строки\n- `src/a.py:12` — Роль\n")
    brief = client.get(_KEY, params={"project": "PRI"}).json()["brief"]
    assert brief["status"] == "available" and "ревизия" in brief["reason"]
    assert [(c["path"], c["line"], c["available"]) for c in brief["citations"]] == [
        ("foo.py", None, False), ("src/a.py", 12, False),
    ]


def test_legacy_snapshot_is_the_brief_commit_and_never_used_for_changed_text(client, checkout):
    root, file, _ = checkout
    file.write_text("## Relevant code\n- `example.py:2-3` — Расчёт результата.\n")
    (root / "example.py").write_text("one\nsource at save\nthree\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "save historical brief")
    save = git(root, "rev-parse", "HEAD")
    (root / "example.py").write_text("later source\n")
    git(root, "add", "example.py")
    git(root, "commit", "-qm", "change code after the brief")

    params = {"project": "PRI", "repo": _REPO}
    original = client.get(_KEY, params=params).json()["brief"]
    assert original["revision_kind"] == "brief_snapshot" and original["revision"] == save
    assert "сохранения" in original["reason"]
    assert original["citations"][0]["available"] and original["citations"][0]["line"] == 2
    source = client.get(_KEY + "/citations/0", params={**params, "version": original["version"]})
    assert source.json()["revision"] == save and source.json()["lines"][1] == "source at save"

    file.write_text(file.read_text() + "\nНовый контекст\n")
    edited = client.get(_KEY, params=params).json()["brief"]
    assert edited["revision"] is None and not edited["citations"][0]["available"]
    file.write_text(" <!-- reviewer:brief-provenance{} -->\n" + file.read_text())
    git(root, "add", ".")
    git(root, "commit", "-qm", "malformed provenance")
    invalid = client.get(_KEY, params=params).json()["brief"]
    assert invalid["revision_kind"] is None and not invalid["citations"][0]["available"]


def test_deleted_brief_uses_git_history_and_ignores_untrusted_symlink(client, checkout, tmp_path):
    root, file, _ = checkout
    file.unlink()
    git(root, "add", "-u")
    git(root, "commit", "-qm", "remove saved brief")
    outside = tmp_path / "outside-private"
    outside.write_text("private")
    file.symlink_to(outside)
    brief = client.get(_KEY, params={"project": "PRI"}).json()["brief"]
    assert brief["status"] == "available" and "Бриф" in brief["text"] and "private" not in brief["text"]


def test_finds_brief_in_tracked_branch_and_rejects_mismatched_clone(client, checkout):
    root, _, _ = checkout
    git(root, "checkout", "-qb", "older", "HEAD~1")
    assert client.get(_KEY, params={"project": "PRI"}).json()["brief"]["status"] == "available"
    assert project_clone("elsewhere/repo", str(root), Settings(_env_file=None)) is None


def test_only_linked_worktree_can_override_registered_copy(client, checkout, monkeypatch, tmp_path):
    root, file, _ = checkout
    worktree = tmp_path / "linked"
    git(root, "worktree", "add", "-q", "--detach", str(worktree), "HEAD")
    local = worktree / file.relative_to(root)
    local.write_text("Рабочий бриф из linked worktree")
    monkeypatch.chdir(worktree)
    brief = client.get(_KEY, params={"project": "PRI"}).json()["brief"]
    assert brief["text"] == local.read_text() and brief["revision"] is None

    other = tmp_path / "same-remote"
    other.mkdir()
    git(other, "init", "-q", "-b", "main")
    git(other, "remote", "add", "origin", f"https://github.com/{_REPO}.git")
    foreign = other / file.relative_to(root)
    foreign.parent.mkdir(parents=True)
    foreign.write_text("Чужая рабочая копия")
    monkeypatch.chdir(other)
    brief = client.get(_KEY, params={"project": "PRI"}).json()["brief"]
    assert brief["revision_kind"] == "verified" and brief["text"] != foreign.read_text()


def test_disambiguates_repositories_and_aliases(client, checkout, monkeypatch):
    root, _, _ = checkout
    clone = project_clone(_REPO, str(root), Settings(_env_file=None))
    original = task_browser._rows
    monkeypatch.setattr(task_browser, "_clone", lambda repo, *_: replace(clone, repo=repo))
    monkeypatch.setattr(task_browser, "_rows", lambda h, q, args=None:
        [(_REPO, str(root)), ("other/repo", str(root))] if "FROM repo_clone" in q
        else original(h, q, args))
    data = client.get(_KEY, params={"project": "PRI"}).json()
    assert data["repo"] is None and data["brief"]["status"] == "select_repo"
    monkeypatch.setattr(task_browser, "_rows", lambda *args: [_TASK, _TASK])
    assert client.get(_KEY, params={"project": "PRI"}).status_code == 409


@pytest.mark.integration
def test_brief_names_respect_canonical_ownership_and_project(checkout, tmp_path):
    import psycopg

    root, file, _ = checkout
    for name in ("ID-11", "ID-22", "TOKEN-1", "SHARED"):
        (file.parent / f"2026-02-02-{name}-context.md").write_text(name)
    (file.parent / "2026-03-02-PRI-94-saved.md").write_text(
        file.read_text().replace("# Бриф", "# Публикация страницы"))
    (file.parent / "9999-04-04-PRI-94-PRI-77-ambiguous.md").write_text("# Две карточки")
    other_repo = "other/project"
    other = tmp_path / "other"
    git(root, "clone", "-q", str(root), str(other))
    git(other, "remote", "set-url", "origin", f"https://github.com/{other_repo}.git")
    (other / ".review.yml").write_text("task_board: {project: OTHER, type: jira}")
    git(other, "add", ".review.yml")
    git(other, "commit", "-qm", "other project")
    (other / DEFAULT.briefs_dir / "2026-03-01-token-1.md").write_text("Другой проект")

    with psycopg.connect(Settings().pg_dsn, autocommit=True) as conn:
        conn.execute("""CREATE TEMP TABLE tasks (
            id serial PRIMARY KEY, key text, aliases text[], title text, status text,
            project text, url text, description text)""")
        conn.execute("CREATE TEMP TABLE repo_clone (repo text, path text)")
        conn.execute("INSERT INTO repo_clone VALUES (%s, %s), (%s, %s)",
                     (_REPO, str(root), other_repo, str(other)))
        conn.execute("""INSERT INTO tasks (key, aliases, title, project) VALUES
            ('ID-11', ARRAY['SHARED', 'id-22'], 'A', 'PRI'),
            ('ID-22', ARRAY['shared', 'iD-11'], 'B', 'PRI'),
            ('ID-33', ARRAY['SHARED', 'Id-11'], 'C', 'PRI'),
            ('ID-44', ARRAY['TOKEN-1'], 'D', 'PRI'),
            ('ID-55', ARRAY['token-1'], 'E', 'OTHER'),
            ('ID-66', ARRAY['shared'], 'Legacy', '')""")
        history = Mock()
        history.connection.side_effect = lambda: nullcontext(conn)
        app = FastAPI()
        app.include_router(task_browser.make_task_router(history, Settings()))
        client = TestClient(app)

        def get(key, project="PRI", **params):
            return client.get(f"/api/tasks/{key}", params={"project": project, **params})

        first = get("ID-11").json()
        assert first["brief"]["text"] == "ID-11" and first["repo"] == _REPO
        assert get("id-22").json()["brief"]["text"] == "ID-22"
        assert get("ID-33").json()["brief"]["status"] == "missing"
        assert get("Shared").status_code == 409
        assert get("ID-44").json()["brief"]["text"] == "TOKEN-1"
        second = get("token-1", "OTHER").json()
        assert second["repo"] == other_repo and second["task"]["key"] == "ID-55"
        assert second["brief"]["text"] == "Другой проект"
        assert get("ID-44", repo=other_repo).status_code == 404
        legacy = get("shared", "").json()
        assert legacy["task"]["key"] == "ID-66" and legacy["repos"] == []
        assert legacy["brief"]["status"] == "unavailable"
        page = client.get("/api/tasks", params={"repo": _REPO, "with_brief": True, "limit": 1}).json()
        assert page["total"] == 5 and page["has_more"]
        assert page["tasks"][0]["key"] == "ID-44" and page["tasks"][0]["has_brief"] is True
        second_page = client.get("/api/tasks", params={
            "repo": _REPO, "with_brief": True, "limit": 5, "offset": 1,
        }).json()
        assert [t["key"] for t in second_page["tasks"]] == ["ID-22", "ID-11", "PRI-94", "PRI-10"]
        assert not second_page["has_more"]
        missing = client.get("/api/tasks", params={"repo": _REPO, "q": "ID-33"}).json()
        assert missing["tasks"][0]["has_brief"] is False
        missing_filtered = client.get("/api/tasks", params={"q": "ID-33", "with_brief": True}).json()
        assert missing_filtered["total"] == 0
        other_filtered = client.get("/api/tasks", params={"repo": other_repo, "with_brief": True}).json()
        assert [t["key"] for t in other_filtered["tasks"]] == ["ID-55"]
        by_name = {r["repo"]: r for r in client.get("/api/tasks/repositories").json()["repositories"]}
        assert by_name[_REPO]["task_count"] == 4 and by_name[_REPO]["brief_only_count"] == 2
        archived = client.get("/api/tasks", params={"q": "Pri-94", "repo": _REPO}).json()
        assert archived["total"] == 1 and archived["tasks"][0]["origin"] == "brief"
        extra = get("pri-94").json()
        assert extra["task"] == {"key": "PRI-94", "project": "PRI", "title": "Публикация страницы",
                                 "description": "", "url": None, "status": None, "origin": "brief",
                                 "aliases": []}
        assert extra["brief"]["path"].endswith("PRI-94-saved.md") and extra["repo"] == _REPO
        source = client.get("/api/tasks/PRI-94/citations/0", params={
            "project": "PRI", "repo": _REPO, "version": extra["brief"]["version"],
        })
        assert source.json()["lines"][1] == "old source"
        assert get("PRI-94", repo=other_repo).status_code == 404
        assert client.get("/api/task-reviews", params={
            "key": "PRI-94", "project": "PRI", "repo": other_repo,
        }).status_code == 404
        assert client.get("/api/task-reviews", params={
            "key": "PRI-77", "project": "PRI", "repo": _REPO,
        }).status_code == 404
        assert get("PRI-77").status_code == 404
        legacy_search = client.get("/api/tasks", params={"q": "ID-66"}).json()
        assert legacy_search["tasks"][0]["has_brief"] is None



def test_only_per_repository_home_policy_exports_a_board_project(monkeypatch, tmp_path):
    import json
    from reviewer.web_repo_projects import configured_board_projects, web_board_projects

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    config = tmp_path / "rag-reviewer"
    folder = config / "repos" / "team"
    folder.mkdir(parents=True)
    (config / "review.yml").write_text("task_board: {type: jira, project: COMMON}")
    (folder / "repo.yml").write_text("task_board: {type: jira, project: OWN}")
    (folder / "bad.yml").write_text("task_board: {type: jira, github_token: value, project: OTHER}")
    repos = ["team/repo", "team/other", "team/bad"]
    assert configured_board_projects(repos) == {"team/repo": "OWN"}
    monkeypatch.setenv("REVIEWER_WEB_BOARD_PROJECTS", json.dumps({
        "team/repo": "MOUNTED", "team/unseen": "X", "team/bad": [],
    }))
    assert web_board_projects(repos) == {"team/repo": "MOUNTED"}


@pytest.mark.integration
def test_repository_catalog_filter_and_offset_without_mounting(monkeypatch):
    import psycopg

    monkeypatch.setenv("REVIEWER_WEB_GIT_VIEWS", "{}")
    monkeypatch.setenv("REVIEWER_WEB_BOARD_PROJECTS", '{"team/board":"P"}')
    from reviewer.web import task_repositories
    monkeypatch.setattr(task_repositories, "_graph_edges", lambda _: [
        {"repo": "team/graph", "key": "shared", "project": "Q"},
        {"repo": "team/ambiguous", "key": "shared", "project": ""},
    ])
    with psycopg.connect(Settings().pg_dsn, autocommit=True) as conn:
        conn.execute("""CREATE TEMP TABLE tasks (
            id serial PRIMARY KEY, key text, aliases text[], title text, status text,
            project text, url text, description text)""")
        conn.execute("CREATE TEMP TABLE repo_clone (repo text, path text)")
        conn.execute("CREATE TEMP TABLE repo_vcs (repo text)")
        conn.execute("CREATE TEMP TABLE index_meta (repo text, ref text)")
        conn.execute("CREATE TEMP TABLE review_runs (repo text)")
        conn.execute("CREATE TEMP TABLE brief_quality (repo text, task_key text)")
        conn.execute("INSERT INTO repo_clone VALUES ('team/board','/foreign/host/path')")
        conn.execute("INSERT INTO repo_vcs VALUES ('team/registered')")
        conn.execute("INSERT INTO index_meta VALUES ('team/indexed','base:dev'), ('','tasks:fake')")
        conn.execute("INSERT INTO review_runs VALUES ('team/reviews'),('team/reviews'),('team/board')")
        conn.execute("""INSERT INTO tasks (key, aliases, title, project, description) VALUES
            ('ID-1', ARRAY['P-1','shared'], 'Первый', 'P', 'https://github.com/team/pr/pull/5'),
            ('ID-2', ARRAY['P-20'], 'Второй', 'P', 'https://github.com/team/board/pull/6'),
            ('ID-3', ARRAY['P-21'], 'Третий', 'P', ''),
            ('ID-4', ARRAY['shared'], 'Четвёртый', 'Q', 'https://bad.test/team/pr/pull/12')""")
        conn.execute("""INSERT INTO brief_quality VALUES ('team/measured','p-1'),
            ('team/measured','SHARED'), ('team/ambiguous','shared'), ('team/board','P-1')""")
        history = Mock()
        history.connection.side_effect = lambda: nullcontext(conn)
        app = FastAPI()
        app.include_router(task_browser.make_task_router(history, Settings()))
        client = TestClient(app)

        entries = client.get("/api/tasks/repositories").json()["repositories"]
        by_name = {r["repo"]: r for r in entries}
        assert "" not in by_name and entries[0]["repo"] == "team/board"
        assert by_name["team/board"] == {
            "repo": "team/board", "projects": ["P"], "clone_available": False,
            "task_count": 3, "run_count": 1, "brief_only_count": 0,
            "sources": ["brief_quality", "clone_registry", "config", "reviews", "task_pr"],
        }
        assert by_name["team/reviews"]["run_count"] == 2 and by_name["team/reviews"]["task_count"] == 0
        assert by_name["team/registered"]["sources"] == ["vcs"]
        assert by_name["team/indexed"]["sources"] == ["index"]
        assert by_name["team/graph"]["task_count"] == 1
        graph_tasks = client.get("/api/tasks", params={"repo": "team/graph"}).json()["tasks"]
        assert [t["key"] for t in graph_tasks] == ["ID-4"]
        for repo, count in (("team/pr", 1), ("team/measured", 1), ("team/ambiguous", 0)):
            assert by_name[repo]["task_count"] == count
            rows = client.get("/api/tasks", params={"repo": repo}).json()
            assert rows["total"] == count and not rows["has_more"]
            if count:
                assert [t["key"] for t in rows["tasks"]] == ["ID-1"]

        params = {"repo": "TEAM/BOARD", "limit": 2}
        page = client.get("/api/tasks", params=params).json()
        assert page["total"] == 3 and page["has_more"] and page["offset"] == 0
        assert [t["key"] for t in page["tasks"]] == ["ID-3", "ID-2"]
        page = client.get("/api/tasks", params={**params, "offset": 2}).json()
        assert [t["key"] for t in page["tasks"]] == ["ID-1"] and not page["has_more"]
        empty = client.get("/api/tasks", params={**params, "offset": 99}).json()
        assert empty["tasks"] == [] and empty["total"] == 3 and not empty["has_more"]
        card = client.get("/api/tasks/P-1", params={"repo": "team/board", "project": "P"})
        assert card.status_code == 200 and card.json()["brief"]["status"] == "unavailable"
        assert client.get("/api/tasks/ID-4", params={"repo": "team/pr", "project": "Q"}).status_code == 404
        assert client.get("/api/tasks/alone").status_code == 422
        assert client.get("/api/tasks/alone", params={"project": "P"}).status_code == 404
        conn.execute("INSERT INTO tasks (key,title,project) VALUES ('repositories','Каталог','Q')")
        reserved = client.get("/api/tasks/repositories", params={"project": "Q"})
        assert reserved.status_code == 200 and reserved.json()["task"]["key"] == "repositories"


@pytest.mark.integration
def test_sql_search_exact_alias_recent_title_and_scopes():
    import psycopg

    with psycopg.connect(Settings().pg_dsn, autocommit=True) as conn:
        conn.execute("""CREATE TEMP TABLE tasks (
            id serial PRIMARY KEY, key text, aliases text[], title text, status text,
            project text, url text, description text)""")
        conn.execute("CREATE TEMP TABLE repo_clone (repo text, path text)")
        conn.execute("""INSERT INTO tasks (key, aliases, title, project) VALUES
            ('ID-1', ARRAY['PRI-1'], 'Старый бриф', 'PRI'),
            ('ID-2', ARRAY['PRI-15'], 'Новый бриф', 'PRI'),
            ('ID-3', ARRAY['P-1'], 'Новый бриф', 'P')""")
        history = Mock()
        history.connection.side_effect = lambda: nullcontext(conn)
        app = FastAPI()
        app.include_router(task_browser.make_task_router(history, Settings()))
        client = TestClient(app)

        def keys(**params):
            response = client.get("/api/tasks", params=params)
            assert response.status_code == 200
            return [t["key"] for t in response.json()["tasks"]]

        assert keys(q="pri-1") == ["ID-1", "ID-2"]
        assert keys(q="НОВЫЙ", project="PRI") == ["ID-2"]
        assert keys() == ["ID-3", "ID-2", "ID-1"]
        assert keys(q="%") == []
        assert client.get("/api/tasks/pri-1", params={"project": "PRI"}).json()["task"]["key"] == "ID-1"
