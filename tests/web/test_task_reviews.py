"""Связь задачи с PR всегда проходит через идентификатор репозитория и номер."""
from __future__ import annotations

from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from reviewer.config.settings import Settings
from reviewer.graph.store import GraphStore
from reviewer.web import task_reviews
from reviewer.web.history import ReviewHistory


def test_pr_urls_from_description_only():
    text = (
        "https://github.com/Foo/Bar/pull/42/files (PR #17). "
        "[MR](https://gitlab.example/team/sub/project/-/merge_requests/3?tab=diffs) "
        "https://example.net/Foo/Bar/pull/5 "
        "https://github.com/a/b/pull/42abc https://github.com/a/b/pull/000 "
        "https://somebody@github.com/Foo/Bar/pull/6"
    )
    assert list(task_reviews._description_prs(text)) == [
        ("Foo/Bar", 42, "https://github.com/Foo/Bar/pull/42"),
        ("team/sub/project", 3, "https://gitlab.example/team/sub/project/-/merge_requests/3"),
    ]


def test_graph_failure_keeps_evidenced_pr_with_no_runs(monkeypatch):
    history = MagicMock()
    conn = history.connection.return_value.__enter__.return_value
    conn.execute.return_value.fetchall.side_effect = [
        [("T-1",)], [("owner/name", 42)], [],
    ]
    monkeypatch.setattr(task_reviews, "read_task", lambda *_: {
        "key": "T-1", "aliases": [], "description": "Сделано в https://github.com/Owner/Name/pull/42",
    })
    graph = MagicMock()
    graph.driver.execute_query.side_effect = RuntimeError("offline")

    result = task_reviews._list_reviews(history, graph, "T-1", "T")

    assert result == {
        "project": "T", "key": "T-1", "graph_available": False,
        "prs": [{"repo": "owner/name", "number": 42, "url": "https://github.com/Owner/Name/pull/42",
                 "sources": ["description", "brief_quality"], "runs": []}],
    }


def test_task_with_no_link_does_not_read_unrelated_runs(monkeypatch):
    history = MagicMock()
    conn = history.connection.return_value.__enter__.return_value
    conn.execute.return_value.fetchall.side_effect = [[("A-1",)], []]
    monkeypatch.setattr(task_reviews, "read_task", lambda *_: {
        "key": "A-1", "description": "Обновить #12 для проекта",
    })
    graph = MagicMock()
    graph.driver.execute_query.return_value = ([], None, None)
    result = task_reviews._list_reviews(history, graph, "A-1", "A")
    assert result["prs"] == [] and result["graph_available"]
    assert conn.execute.call_count == 2


def test_missing_project_and_unknown_task_in_api(monkeypatch):
    app = FastAPI()
    app.include_router(task_reviews.make_task_reviews_router(MagicMock(), Settings()))
    client = TestClient(app)

    def missing(history, key, project):
        assert key == "A-1" and project == "B"
        raise HTTPException(404, "Задача не найдена в указанном проекте.")

    monkeypatch.setattr(task_reviews, "read_task", missing)
    assert client.get("/api/task-reviews", params={"key": "A-1"}).status_code == 422
    assert client.get("/api/task-reviews", params={"key": "A-1", "project": "B"}).status_code == 404


def test_combined_router_requires_auth_for_review_links():
    from reviewer.web.api import make_router

    history = MagicMock()
    app = FastAPI()
    app.include_router(make_router(history, Settings(web_admin_user="reader", web_admin_password="pw")))
    response = TestClient(app).get("/api/task-reviews", params={"key": "P-6", "project": "P"})
    assert response.status_code == 401
    history.connection.assert_not_called()


@pytest.mark.integration
def test_alias_graph_measurements_and_repeated_runs(infrastructure_test_settings):
    """Настоящие SQL и Cypher: один номер в двух репозиториях, общий алиас, NULL-project стаб."""
    settings = infrastructure_test_settings
    history = ReviewHistory(settings.pg_dsn, min_size=1, max_size=1)
    graph = GraphStore(settings.neo4j_uri, settings.neo4j_user, settings.neo4j_password)
    tag = uuid4().hex
    alias = tag + "-alias"
    shared = tag + "-shared"
    other = tag + "-other"
    try:
        # TEMP сохраняется на единственном соединении этого пула.
        with history.connection() as conn:
            conn.execute("""
                CREATE TEMP TABLE tasks (
                    id serial, key text, aliases text[], title text, status text,
                    project text, url text, description text
                );
                CREATE TEMP TABLE brief_quality (task_key text, repo text, pr_number int);
                CREATE TEMP TABLE review_runs (
                    id int PRIMARY KEY, repo text, pr_number int, created_at date, status text
                );
                CREATE TEMP TABLE review_findings (id int, run_id int)
            """)
            conn.execute(
                """INSERT INTO tasks (key, aliases, project, description) VALUES
                   (%s, %s, 'A', 'https://github.com/owner/first/pull/3'),
                   (%s, %s, 'B', '')""",
                (tag, [alias, shared], other, [shared]),
            )
            conn.execute(
                """INSERT INTO brief_quality VALUES
                   (%s, 'owner/second', 3), (%s, 'wrong/ambiguous', 3)""", (alias, shared),
            )
            conn.execute("""
                INSERT INTO review_runs VALUES
                    (1, 'owner/first', 3, '2026-01-01', 'ok'),
                    (2, 'owner/first', 3, '2026-01-02', 'error'),
                    (3, 'owner/second', 3, '2026-01-01', 'ok'),
                    (4, 'owner/third', 3, '2026-01-01', 'ok'),
                    (5, 'owner/first', 4, '2026-01-03', 'ok');
                INSERT INTO review_findings VALUES (10, 1), (11, 1), (12, 3)
            """)
        graph.driver.execute_query(
            "UNWIND $refs AS r "
            "CREATE (t:Task {key:r.key, test:$tag}) SET t.project=r.project "
            "CREATE (t)-[:IMPLEMENTED_BY]->(:PR {test:$tag, repo:r.repo, number:10})",
            refs=[{"key": alias, "project": None, "repo": "owner/graph"},
                  {"key": tag, "project": "B", "repo": "wrong/project"},
                  {"key": shared, "project": None, "repo": "wrong/alias"}], tag=tag,
        )

        response = task_reviews._list_reviews(history, graph, alias, "A")
        assert response["graph_available"] and response["key"] == tag
        prs = {(p["repo"], p["number"]): p for p in response["prs"]}
        assert set(prs) == {("owner/first", 3), ("owner/second", 3), ("owner/graph", 10)}
        assert [(r["id"], r["findings_count"]) for r in prs["owner/first", 3]["runs"]] == [(2, 0), (1, 2)]
        assert [r["id"] for r in prs["owner/second", 3]["runs"]] == [3]
        assert prs["owner/graph", 10]["runs"] == []
        assert prs["owner/second", 3]["url"] is None
        with pytest.raises(HTTPException) as missing:
            task_reviews._list_reviews(history, graph, alias, "B")
        assert missing.value.status_code == 404
    finally:
        try:
            graph.driver.execute_query("MATCH (n {test:$tag}) DETACH DELETE n", tag=tag)
        finally:
            graph.close()
            history.close()
