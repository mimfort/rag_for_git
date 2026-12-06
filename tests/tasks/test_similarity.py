from contextlib import nullcontext
from unittest.mock import MagicMock

import numpy as np
import pytest
from pgvector import Vector
from pydantic import ValidationError

from reviewer.config.settings import Settings
from reviewer.rrf import RRF_K
from reviewer.tasks.graph import TaskGraph
from reviewer.tasks.similarity import refresh_similar_tasks
from reviewer.tasks.store import TaskHit


class Corpus:
    def __init__(self):
        self.rows = [("APP-1", "same day", "content", "vector")]
        self.ranked = [("APP-1", .032), ("APP-4", .031), ("APP-5", .030),
                       ("APP-6", .0299), ("APP-7", .016)]
        self.vector_reads = 0
        self.lexical_hash = "index-a"

    def similarity_snapshot(self, project):
        assert project == "APP"
        return nullcontext(self)

    def lexical_corpus_hash(self, conn):
        return self.lexical_hash

    def similarity_inputs(self, conn, project):
        return list(self.rows)

    def similarity_vectors(self, conn, project):
        self.vector_reads += 1
        return [(key, title, Vector([.1, .2])) for key, title, _, _ in self.rows]

    def search(self, title, vector, *, top_k, candidates, project, connection):
        assert title == "same day" and len(vector) == 2 and connection is self
        assert top_k == 4 and candidates == 50 and project == "APP"
        return [TaskHit(k, "", None, s) for k, s in self.ranked[:top_k]]


class Graph:
    def __init__(self):
        self.state = {}
        self.edges = []
        self.foreign_edges = 0

    def similarity_state(self, project):
        return {**self.state, "actual_edges": len(self.edges), "foreign_edges": self.foreign_edges}

    def replace_similar_tasks(self, project, edges, signature, min_score, version):
        self.state = {"signature": signature, "edges": len(edges)}
        self.edges = edges
        self.foreign_edges = 0


def test_reuses_vectors_and_signature_threshold_project_and_vector_changes():
    store, graph = Corpus(), Graph()

    def run(score=.030):
        return refresh_similar_tasks(store, graph, "APP", [], score)[0]

    assert run() == {"project": "APP", "tasks": 1, "edges": 2, "status": "updated",
                     "method": "rrf", "min_score": .030}
    assert graph.edges == [
        {"source": "APP-1", "target": "APP-4", "rank": 1, "score": .031},
        {"source": "APP-1", "target": "APP-5", "rank": 2, "score": .030},
    ]
    assert run()["status"] == "unchanged" and store.vector_reads == 1
    assert run(.0315)["edges"] == 0 and store.vector_reads == 2
    store.rows[0] = ("APP-1", "same day", "content", "different vector")
    assert run(.0315)["status"] == "updated"


def test_changed_global_bm25_input_and_missing_graph_edges_invalidate_snapshot():
    store, graph = Corpus(), Graph()

    def run():
        return refresh_similar_tasks(store, graph, "APP", [], .030)[0]["status"]

    assert run() == "updated"
    assert run() == "unchanged"
    # Same APP vectors but another project has changed document frequencies.
    store.lexical_hash = "index-b"
    assert run() == "updated" and store.vector_reads == 2
    # DETACH DELETE then recreate the very same task nodes without their edges.
    graph.edges.clear()
    assert graph.state["edges"] == 2
    assert run() == "updated" and len(graph.edges) == 2
    graph.foreign_edges = 1  # An incoming recommendation predates a board move.
    assert run() == "updated" and graph.foreign_edges == 0
    assert run() == "unchanged"


@pytest.mark.parametrize("embedding", [[.1, .2], np.array([.1, .2]), Vector([.1, .2])])
def test_pgvector_loader_representations(embedding):
    store = Corpus()
    store.similarity_vectors = lambda conn, project: [("APP-1", "same day", embedding)]
    assert refresh_similar_tasks(store, Graph(), "APP", [], .030)[0]["edges"] == 2


def test_retrieval_failure_preserves_previous_snapshot_and_retries():
    store, graph = Corpus(), Graph()
    refresh_similar_tasks(store, graph, "APP", [], .030)
    before = graph.state.copy(), list(graph.edges)
    store.rows[0] = ("APP-1", "same day", "different content", "vector")
    store.search = MagicMock(side_effect=RuntimeError("remote credentials should remain private"))
    result, = refresh_similar_tasks(store, graph, "APP", [], .030)
    assert result == {"project": "APP", "status": "unavailable", "reason": "RuntimeError"}
    assert (graph.state, graph.edges) == before
    store.search = MagicMock(return_value=[])
    assert refresh_similar_tasks(store, graph, "APP", [], .030)[0]["status"] == "updated"
    assert graph.edges == []


def test_graph_replacement_is_one_transaction_and_requires_every_scoped_endpoint():
    driver, tx = MagicMock(), MagicMock()
    session = driver.session.return_value.__enter__.return_value
    session.execute_write.side_effect = lambda operation: operation(tx)
    tx.run.return_value.single.return_value = {"written": 0}
    with pytest.raises(ValueError):
        TaskGraph(driver).replace_similar_tasks(
            "APP", [{"source": "A", "target": "B", "rank": 1, "score": .031}], "s", .030, "v"
        )
    queries = [call.args[0] for call in tx.run.call_args_list]
    assert len(queries) == 3
    assert all("SIMILAR_TO" in query and "TASK_LINK" not in query for query in queries)
    assert "coalesce(old.project,'')<>$project DELETE r" in queries[1]
    assert "key:e.source, project:$project" in queries[2] and "key:e.target, project:$project" in queries[2]
    session.execute_write.assert_called_once()


@pytest.mark.parametrize("threshold", [0.0, 1/(RRF_K+1), 0.1, float("nan")])
def test_configured_threshold_requires_both_retrieval_channels(threshold):
    with pytest.raises(ValidationError):
        Settings(task_similarity_min_rrf=threshold)
