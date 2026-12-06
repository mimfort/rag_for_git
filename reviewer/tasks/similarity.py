"""Materialize directed recommendations from the scoped, already-indexed board corpus."""
from __future__ import annotations

import hashlib
import json
import logging

from reviewer.index.store import vector_to_list
from reviewer.rrf import RRF_K

log = logging.getLogger(__name__)
VERSION = "task-rrf-v2"
LIMIT = 3
CANDIDATES = 50


def refresh_project(store, graph, project: str, min_score: float) -> dict:
    report = {"project": project, "method": "rrf", "min_score": min_score}
    with store.similarity_snapshot(project) as conn:
        inputs = store.similarity_inputs(conn, project)
        lexical_hash = store.lexical_corpus_hash(conn)
        signature = hashlib.sha256(json.dumps(
            [VERSION, RRF_K, LIMIT, CANDIDATES, min_score, lexical_hash, inputs], ensure_ascii=False,
            separators=(",", ":"),
        ).encode()).hexdigest()
        report["tasks"] = len(inputs)
        state = graph.similarity_state(project)
        if (state.get("signature") == signature and state["edges"] == state["actual_edges"]
                and state["foreign_edges"] == 0):
            return {**report, "status": "unchanged", "edges": state["edges"]}

        edges = []
        for source, title, embedding in store.similarity_vectors(conn, project):
            if not title.strip():
                continue
            hits = store.search(title, vector_to_list(embedding), top_k=LIMIT + 1, candidates=CANDIDATES,
                                project=project, connection=conn)
            ranked = [h for h in hits if h.key != source and h.score >= min_score][:LIMIT]
            edges.extend({"source": source, "target": h.key, "rank": rank, "score": h.score}
                         for rank, h in enumerate(ranked, 1))
        graph.replace_similar_tasks(project, edges, signature, min_score, VERSION)
        return {**report, "status": "updated", "edges": len(edges)}


def refresh_similar_tasks(store, graph, board: str | None, active_keys: list[str], min_score: float) -> list[dict]:
    if graph is None:
        return [{"project": board, "status": "unavailable", "reason": "graph unavailable"}]
    results = []
    try:
        projects = [board] if board else store.similarity_projects(active_keys)
    except Exception as exc:
        return [{"project": board, "status": "unavailable", "reason": type(exc).__name__}]
    for project in projects:
        try:
            results.append(refresh_project(store, graph, project, min_score))
        except Exception as exc:
            log.warning("Task similarity refresh failed for %s (%s)", project, type(exc).__name__)
            results.append({"project": project, "status": "unavailable", "reason": type(exc).__name__})
    return results
