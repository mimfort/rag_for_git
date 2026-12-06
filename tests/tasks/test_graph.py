from uuid import uuid4

import pytest

from reviewer.config.settings import Settings
from reviewer.graph.store import GraphStore
from reviewer.tasks.graph import PRRef, TaskGraph


@pytest.fixture
def graph_store():
    s = Settings()
    g = GraphStore(s.neo4j_uri, s.neo4j_user, s.neo4j_password)
    yield g
    g.close()


@pytest.fixture
def task_graph(graph_store):
    return TaskGraph(graph_store.driver)


class _FakeDriver:
    def __init__(self, records=None):
        self.calls = []
        self._records = records if records is not None else []

    def execute_query(self, query, **params):
        self.calls.append((query, params))
        return (self._records, None, None)


def test_upsert_task_codes_are_key_plus_aliases_deduped():
    d = _FakeDriver()
    TaskGraph(d).upsert_task("ID-1", ["PRI-2", "ID-1"], "T", "Open", "u")
    _query, params = d.calls[0]
    assert params["key"] == "ID-1"
    assert params["codes"] == ["ID-1", "PRI-2"]  # key first, self-alias dropped


def test_upsert_links_filters_keyless_and_counts():
    d = _FakeDriver()
    n = TaskGraph(d).upsert_links("ID-1", [
        {"key": "ID-2", "title": "child", "type": "subtask"},
        {"title": "no key"},  # dropped
    ])
    assert n == 1
    _query, params = d.calls[0]
    assert params["rows"] == [{"key": "ID-2", "title": "child", "type": "subtask"}]


def test_upsert_links_empty_does_not_query():
    d = _FakeDriver()
    assert TaskGraph(d).upsert_links("ID-1", []) == 0
    assert d.calls == []


def test_replace_links_empty_still_deletes_outgoing_in_one_query():
    d = _FakeDriver()

    assert TaskGraph(d).replace_links("ID-1", []) == 0

    assert len(d.calls) == 1
    query, params = d.calls[0]
    assert "(t)-[old:TASK_LINK]->()" in query
    assert "DELETE old" in query
    assert params == {"key": "ID-1", "rows": []}


def test_replace_links_filters_defaults_and_deduplicates_snapshot():
    d = _FakeDriver()
    links = [
        {"key": "ID-2", "title": "child", "type": "subtask"},
        {"key": "ID-2", "title": "duplicate", "type": "subtask"},
        {"key": "ID-2"},
        {"title": "keyless"},
    ]

    assert TaskGraph(d).replace_links("ID-1", links) == 2

    assert len(d.calls) == 1
    query, params = d.calls[0]
    assert params["rows"] == [
        {"key": "ID-2", "title": "child", "type": "subtask"},
        {"key": "ID-2", "title": "", "type": "relates"},
    ]
    assert "MATCH (t:Task {key: $key})" in query
    assert "(t)-[old:TASK_LINK]->()" in query
    assert "MERGE (t)-[:TASK_LINK {type: lk.type}]->(n)" in query


def test_link_pr_params():
    d = _FakeDriver()
    pr = PRRef(repo="o/r", number=7, url="https://github.com/o/r/pull/7", sha="abc")
    TaskGraph(d).link_pr("ID-1", pr, ["a.py#foo", "b.py#bar"])
    _query, params = d.calls[0]
    assert params["key"] == "ID-1"
    assert params["pid"] == "o/r#7"
    assert params["repo"] == "o/r" and params["number"] == 7 and params["sha"] == "abc"
    assert params["touched"] == ["a.py#foo", "b.py#bar"]


def test_link_pr_sha_set_is_conditional():
    """sha проставляется условно: пустой sha не должен затирать существующий."""
    d = _FakeDriver()
    pr = PRRef(repo="o/r", number=7, url="https://github.com/o/r/pull/7", sha="")
    TaskGraph(d).link_pr("ID-1", pr, [])
    query, params = d.calls[0]
    assert "CASE WHEN $sha" in query
    assert params["sha"] == ""


def test_link_prs_batch_single_query():
    """link_prs_batch отправляет ровно один execute_query с UNWIND $rows."""
    d = _FakeDriver()
    pairs = [
        ("ID-1", PRRef(repo="o/r", number=7, url="https://github.com/o/r/pull/7", sha="")),
        ("ID-2", PRRef(repo="o/r", number=8, url="https://github.com/o/r/pull/8", sha="abc")),
    ]
    n = TaskGraph(d).link_prs_batch(pairs)
    assert n == 2
    assert len(d.calls) == 1
    query, params = d.calls[0]
    assert "UNWIND $rows" in query
    assert "IMPLEMENTED_BY" in query
    rows = params["rows"]
    assert len(rows) == 2
    assert rows[0]["key"] == "ID-1" and rows[0]["pid"] == "o/r#7"
    assert rows[1]["key"] == "ID-2" and rows[1]["sha"] == "abc"


def test_link_prs_batch_empty_noop():
    d = _FakeDriver()
    assert TaskGraph(d).link_prs_batch([]) == 0
    assert d.calls == []


def test_task_context_parses_record():
    rec = {
        "key": "ID-1", "title": "T", "status": "Open", "url": "u",
        "prs": [{"id": "o/r#7", "url": "pr", "sha": "abc", "touched": ["a.py#foo"]}],
        "linked": [{"key": "ID-2", "title": "child", "status": "Done",
                    "type": "subtask", "prs": [{"id": "o/r#8", "url": "pr8"}]}],
    }
    ctx = TaskGraph(_FakeDriver([rec])).task_context("ID-1")
    assert ctx["key"] == "ID-1"
    assert ctx["prs"][0]["touched"] == ["a.py#foo"]
    assert ctx["linked"][0]["type"] == "subtask"


def test_task_context_empty_when_no_record():
    assert TaskGraph(_FakeDriver([])).task_context("ZZ-9") == {}


def test_task_context_dedups_linked_by_key_and_type():
    rec = {
        "key": "ID-1", "title": "T", "status": "Open", "url": "u", "prs": [],
        "linked": [
            {"key": "ID-2", "title": "child", "status": None, "type": "subtask", "prs": []},
            # дубль того же соседа (взаимное ребро) — схлопывается
            {"key": "ID-2", "title": "child", "status": None, "type": "subtask", "prs": []},
            # тот же key, но другой type — остаётся
            {"key": "ID-2", "title": "child", "status": None, "type": "relates", "prs": []},
        ],
    }
    ctx = TaskGraph(_FakeDriver([rec])).task_context("ID-1")
    assert [(n["key"], n["type"]) for n in ctx["linked"]] == [
        ("ID-2", "subtask"), ("ID-2", "relates")]


def test_upsert_task_sets_project_property():
    d = _FakeDriver()
    TaskGraph(d).upsert_task("ID-1", [], "T", "Open", "u", project="PRI")
    query, params = d.calls[0]
    assert params["project"] == "PRI"
    assert "t.project=$project" in query


def test_task_context_filters_neighbors_by_project():
    d = _FakeDriver(records=[])
    TaskGraph(d).task_context("ID-1", project="PRI")
    query, params = d.calls[0]
    assert params["project"] == "PRI"
    assert "n.project = $project" in query


def test_list_keys_scoped_by_project():
    d = _FakeDriver(records=[])
    TaskGraph(d).list_keys(project="PRI")
    query, params = d.calls[0]
    assert params["project"] == "PRI"
    assert "t.project = $project" in query


def test_keys_with_prs_scoped_by_project():
    d = _FakeDriver(records=[])
    TaskGraph(d).keys_with_prs(project="PRI")
    query, params = d.calls[0]
    assert params["project"] == "PRI"
    assert "t.project = $project" in query


def test_count_scoped_by_project():
    d = _FakeDriver(records=[{"n": 5}])
    n = TaskGraph(d).count(project="PRI")
    assert n == 5
    query, params = d.calls[0]
    assert params["project"] == "PRI"
    assert "t.project = $project" in query
    assert "count(t)" in query


def test_count_all_when_no_project():
    d = _FakeDriver(records=[{"n": 12}])
    assert TaskGraph(d).count() == 12
    _query, params = d.calls[0]
    assert params["project"] == ""


def test_count_zero_when_empty():
    assert TaskGraph(_FakeDriver(records=[])).count() == 0


@pytest.mark.integration
def test_link_pr_scopes_touched_symbol_by_repo(task_graph, graph_store):
    """TOUCHES создаёт :Symbol с repo=pr.repo — изоляция по репозиторию работает."""
    graph_store.init_schema()
    graph_store.clear()
    pr = PRRef(repo="a/x", number=1, url="u", sha="s")
    task_graph.link_pr("ID-1", pr, ["m.py#foo"])
    assert graph_store.find_symbol("a/x", "foo") == ["m.py#foo"]
    assert graph_store.find_symbol("b/y", "foo") == []


@pytest.mark.integration
def test_similarity_snapshot_detects_recreated_nodes_and_cleans_both_sides_of_board_move(
    task_graph, graph_store,
):
    prefix = uuid4().hex
    original, destination = f"{prefix}-A", f"{prefix}-B"
    x, y = f"{prefix}-1", f"{prefix}-2"
    edges = [{"source": a, "target": b, "rank": 1, "score": .031} for a, b in [(x, y), (y, x)]]
    try:
        for key in (x, y):
            task_graph.upsert_task(key, [], key, None, None, original)
        task_graph.replace_similar_tasks(original, edges, "original", .030, "v")
        task_graph.replace_similar_tasks(destination, [], "destination", .030, "v")
        task_graph.delete_tasks([y])
        task_graph.upsert_task(y, [], y, None, None, original)
        assert task_graph.similarity_state(original) == {
            "signature": "original", "edges": 2, "actual_edges": 0, "foreign_edges": 0,
        }

        task_graph.replace_similar_tasks(original, edges, "original", .030, "v")
        assert task_graph.similarity_state(original)["actual_edges"] == 2
        task_graph.upsert_links(x, [{"key": y, "type": "relates"}])
        task_graph.upsert_task(y, [], y, None, None, destination)
        assert task_graph.similarity_state(destination)["foreign_edges"] == 2
        task_graph.replace_similar_tasks(destination, [], "destination", .030, "v")
        assert task_graph.similarity_state(destination)["foreign_edges"] == 0
        records, _, _ = graph_store.driver.execute_query(
            "MATCH (:Task {key:$x})-[r]-(:Task {key:$y}) RETURN type(r) AS type",
            x=x, y=y, routing_="r",
        )
        assert [r["type"] for r in records] == ["TASK_LINK"]
    finally:
        task_graph.delete_tasks([x, y])
        graph_store.driver.execute_query(
            "MATCH (s:TaskSimilaritySnapshot) WHERE s.project IN $projects DELETE s",
            projects=[original, destination],
        )
