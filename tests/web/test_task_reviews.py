"""Связь задачи с PR всегда проходит через идентификатор репозитория и номер."""
from __future__ import annotations

from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from reviewer.config.settings import Settings
from reviewer.graph.store import GraphStore
from reviewer.web import task_browser, task_reviews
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
    task = {
        "key": "T-1", "aliases": [], "description": "Сделано в https://github.com/Owner/Name/pull/42",
    }
    graph = MagicMock()
    graph.driver.execute_query.side_effect = RuntimeError("offline")

    result = task_reviews.list_task_reviews(history, graph, task, "T")

    assert result == {
        "project": "T", "key": "T-1", "graph_available": False, "similar_tasks": [],
        "prs": [{"repo": "owner/name", "number": 42, "url": "https://github.com/Owner/Name/pull/42",
                 "title": None, "related_tasks": [], "sources": ["description", "brief_quality"], "runs": []}],
    }


def test_task_with_no_link_does_not_read_unrelated_runs(monkeypatch):
    history = MagicMock()
    conn = history.connection.return_value.__enter__.return_value
    conn.execute.return_value.fetchall.side_effect = [[("A-1",)], []]
    task = {
        "key": "A-1", "description": "Обновить #12 для проекта",
    }
    graph = MagicMock()
    graph.driver.execute_query.return_value = ([], None, None)
    result = task_reviews.list_task_reviews(history, graph, task, "A")
    assert result["prs"] == [] and result["graph_available"]
    assert conn.execute.call_count == 2


def test_missing_project_and_unknown_task_in_api(monkeypatch):
    app = FastAPI()
    app.include_router(task_browser.make_task_router(MagicMock(), Settings()))
    client = TestClient(app)

    def missing(history, key, project):
        assert key == "A-1" and project == "B"
        raise HTTPException(404, "Задача не найдена в указанном проекте.")

    monkeypatch.setattr(task_browser, "read_task", missing)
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
                    id int PRIMARY KEY, repo text, pr_number int, created_at date, status text, dry_run boolean DEFAULT true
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

        graph.driver.execute_query(
            "MATCH (p:PR {test:$tag, repo:'owner/graph'}) SET p.title='Verified change' "
            "CREATE (s:Task {key:$sibling, project:'A', test:$tag})-[:IMPLEMENTED_BY]->(p)",
            tag=tag, sibling=tag + "-sibling",
        )
        with history.connection() as conn:
            conn.execute("INSERT INTO tasks (key, aliases, title, project) VALUES (%s, %s, %s, 'A')",
                         (tag + "-sibling", ["A-204"], "Другой участник PR"))
        response = task_reviews.list_task_reviews(history, graph, task_browser.read_task(history, alias, "A"), "A")
        assert response["graph_available"] and response["key"] == tag
        prs = {(p["repo"], p["number"]): p for p in response["prs"]}
        assert set(prs) == {("owner/first", 3), ("owner/second", 3), ("owner/graph", 10)}
        assert [(r["id"], r["findings_count"]) for r in prs["owner/first", 3]["runs"]] == [(2, 0), (1, 2)]
        assert [r["id"] for r in prs["owner/second", 3]["runs"]] == [3]
        assert prs["owner/graph", 10]["runs"] == []
        graph.driver.execute_query(
            "MATCH (s:Task {key:$key, test:$tag}) "
            "CREATE (s)-[:IMPLEMENTED_BY]->(:PR {test:$tag, repo:'another/repo', number:10, title:'Follow-up'}) "
            "CREATE (s)-[:SIMILAR_TO {method:'rrf'}]->(n:Task {key:$near, project:'A', test:$tag}) "
            "CREATE (n)-[:IMPLEMENTED_BY]->(:PR {test:$tag, repo:'unrelated/repo', number:10})",
            key=tag + "-sibling", near=tag + "-similar", tag=tag,
        )
        selected = task_reviews.list_task_reviews(history, graph, task_browser.read_task(history, alias, "A"),
                                                  "A", selected=("owner/graph", 10))
        viewed = next(p for p in selected["prs"] if p["repo"] == "owner/graph")
        routes = {(p["repo"], p["number"]): [v["key"] for v in p["via_tasks"]] for p in viewed["peer_prs"]}
        assert routes == {("owner/first", 3): [tag], ("owner/second", 3): [tag],
                          ("another/repo", 10): [tag + "-sibling"]}
        assert viewed["peer_prs_more"] is False
        assert all("peer_prs" not in p for p in selected["prs"] if p != viewed)
        assert prs["owner/graph", 10]["title"] == "Verified change"
        assert prs["owner/graph", 10]["related_tasks"] == [{
            "key": tag + "-sibling", "project": "A", "label": "A-204", "title": "Другой участник PR",
        }]
        assert prs["owner/first", 3]["related_tasks"] == []
        assert prs["owner/first", 3]["runs"][0]["dry_run"] is True
        assert prs["owner/second", 3]["url"] is None
        graph.driver.execute_query(
            "CREATE (s:Task {key:$id, codes:[$code], project:'A', test:$tag}) "
            "WITH s UNWIND ['owner/archive', 'other/archive'] AS repo "
            "CREATE (s)-[:IMPLEMENTED_BY]->(:PR {repo:repo, number:10, test:$tag})",
            id=tag + "-archived", code=tag + "-external", tag=tag,
        )
        archived = task_reviews.list_task_reviews(history, graph, {"key": tag + "-external"}, "A",
                                                  {"owner/archive"})
        assert archived["graph_available"]
        assert [(p["repo"], p["number"]) for p in archived["prs"]] == [("owner/archive", 10)]
        assert task_reviews.list_task_reviews(history, graph, {"key": tag + "-external"}, "B",
                                              {"owner/archive"})["prs"] == []
        with pytest.raises(HTTPException) as missing:
            task_browser.read_task(history, alias, "B")
        assert missing.value.status_code == 404
    finally:
        try:
            graph.driver.execute_query("MATCH (n {test:$tag}) DETACH DELETE n", tag=tag)
        finally:
            graph.close()
            history.close()


@pytest.mark.integration
def test_semantic_edges_are_outgoing_project_scoped_and_can_exist_without_pr(infrastructure_test_settings):
    settings = infrastructure_test_settings
    history = ReviewHistory(settings.pg_dsn, min_size=1, max_size=1)
    graph = GraphStore(settings.neo4j_uri, settings.neo4j_user, settings.neo4j_password)
    tag = uuid4().hex
    try:
        with history.connection() as conn:
            conn.execute("CREATE TEMP TABLE tasks (key text, aliases text[], title text, project text)")
            conn.execute("CREATE TEMP TABLE brief_quality (task_key text, repo text, pr_number int)")
            conn.execute("INSERT INTO tasks VALUES (%s, ARRAY['A-7'], 'Тема', 'A')", (tag + "-neighbor",))
        graph.driver.execute_query(
            "CREATE (s:Task {key:$tag, project:'A', test:$tag}) "
            "WITH s UNWIND $refs AS ref "
            "CREATE (t:Task {key:$tag + ref.suffix, project:ref.board, test:$tag}) "
            "CREATE (s)-[:SIMILAR_TO {method:ref.method, rank:ref.rank, score:0.032}]->(t)",
            tag=tag, refs=[
                {"suffix": "-neighbor", "board": "A", "method": "rrf", "rank": 1},
                {"suffix": "-deleted", "board": "A", "method": "rrf", "rank": 2},
                {"suffix": "-other-board", "board": "B", "method": "rrf", "rank": 3},
            ],
        )
        result = task_reviews.list_task_reviews(history, graph, {"key": tag}, "A")
        assert result["graph_available"] and result["prs"] == []
        assert result["similar_tasks"] == [{"key": tag + "-neighbor", "project": "A",
            "label": "A-7", "title": "Тема", "rank": 1, "score": 0.032}]
        assert task_reviews.list_task_reviews(history, graph, {"key": tag + "-neighbor"}, "A")["similar_tasks"] == []
    finally:
        try:
            graph.driver.execute_query("MATCH (n {test:$tag}) DETACH DELETE n", tag=tag)
        finally:
            graph.close()
            history.close()
