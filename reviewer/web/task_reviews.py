"""Связанные PR задачи и история их прогонов из локальных индексов."""
from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from urllib.parse import urlsplit

from psycopg.types.json import Jsonb

from reviewer.graph.store import GraphStore
from reviewer.services.repo_id import normalize_repo
from reviewer.tasks.pr_backlink import parse_pr_url
from reviewer.web.history import ReviewHistory

log = logging.getLogger(__name__)

# Берём только URL самого PR/MR. Хвосты Markdown, якоря и параметры в ссылку
# не входят; «pull/7xyz» не является ссылкой на PR 7.
_PR_URL = re.compile(
    r"""https?://[^\s<>"'()\[\]?#]+?/(?:pull|-/merge_requests)/[1-9]\d{0,9}(?=$|[/\s?#<>"'()\[\],.;])"""
)


def _pr_target(url: str):
    try:
        split = urlsplit(url)
        if not split.hostname or split.username is not None or "\\" in url:
            return None
    except ValueError:
        return None
    target = parse_pr_url(url)
    # GitHubProvider обслуживает github.com; URL произвольного сайта с /pull/
    # в пути не подтверждает связь с одноимённым репозиторием GitHub.
    if target and target.platform == "github" and split.hostname != "github.com":
        return None
    return target


def _verified_url(repo: str, number: int, url: str | None) -> str | None:
    if url and _PR_URL.fullmatch(url):
        target = _pr_target(url)
        if target and target.number == number and f"{target.owner}/{target.repo}".lower() == repo:
            return url
    return None


def _card(key: str, project: str, aliases: list | None, title: str | None) -> dict:
    label = next((a for a in aliases or [] if a.startswith(project + "-")), key)
    return {"key": key, "project": project, "label": label, "title": title}


def _description_prs(description: str) -> Iterator[tuple[str, int, str]]:
    for match in _PR_URL.finditer(description or ""):
        url = match.group()
        target = _pr_target(url)
        if target:
            yield f"{target.owner}/{target.repo}", target.number, url


def _graph_prs(graph: GraphStore, canonical: str, codes: list[str], project: str, *, archive: bool):
    # publish_review может записать ребро на стаб с ключом-алиасом без project.
    # Его присоединяем, только если в Postgres этот код однозначен среди всех задач.
    if archive:
        # Из файла известен внешний код, а канонический key в Neo4j может быть ID трекера.
        # Не выбираем владельца произвольно, если совпало несколько узлов данной доски.
        records, _, _ = graph.driver.execute_query(
            "MATCH (t:Task {project:$project}) WHERE t.key = $key OR $key IN t.codes "
            "WITH collect(t) AS owners WHERE size(owners) = 1 "
            "UNWIND owners AS owner MATCH (owner)-[e:IMPLEMENTED_BY]->(p:PR) "
            "RETURN DISTINCT p.repo AS repo, p.number AS number, p.url AS url, e.evidence AS evidence",
            key=canonical, project=project, routing_="r",
        )
        return records
    records, _, _ = graph.driver.execute_query(
        "UNWIND $keys AS k "
        "MATCH (t:Task {key:k})-[e:IMPLEMENTED_BY]->(p:PR) "
        "WHERE (t.key = $canonical AND t.project = $project) OR "
        "(t.key IN $codes AND (coalesce(t.project, '') = '' OR t.project = $project)) "
        "RETURN DISTINCT p.repo AS repo, p.number AS number, p.url AS url, e.evidence AS evidence",
        keys=list(dict.fromkeys([canonical, *codes])), canonical=canonical,
        codes=codes, project=project, routing_="r",
    )
    return records


def _read_neighbors(history: ReviewHistory, graph: GraphStore, prs: dict, canonical: str, project: str):
    """Рёбра соседей разрешаются в карточки той же доски одним запросом по всему набору PR."""
    records, _, _ = graph.driver.execute_query(
        "UNWIND $refs AS ref MATCH (p:PR {repo:ref.repo, number:ref.number}) "
        "OPTIONAL MATCH (p)<-[:IMPLEMENTED_BY]-(s:Task) "
        "WHERE coalesce(s.project, '') IN ['', $project] "
        "RETURN DISTINCT p.repo AS repo, p.number AS number, p.title AS title, "
        "s.key AS key, s.project AS project",
        refs=[{"repo": r, "number": n} for r, n in prs], project=project, routing_="r",
    )
    edges = []
    for row in records:
        if row["title"]:
            prs[row["repo"], row["number"]]["title"] = row["title"]
        if row["key"] and row["key"] != canonical:
            edges.append({k: row[k] for k in ("repo", "number", "key", "project")})
    if not edges:
        return
    with history.connection() as conn:
        rows = conn.execute(
            """
            WITH matched AS (
                SELECT e.repo, e.number, t.key, t.project, t.aliases, t.title,
                    coalesce(e.project, '') <> '' AND t.key = e.key AS canonical_owner,
                    count(*) FILTER (WHERE t.key = e.key) OVER owners AS exact_matches,
                    count(*) OVER owners AS matches
                FROM jsonb_to_recordset(%s) AS e(repo text, number int, key text, project text)
                JOIN tasks t ON (coalesce(e.project, '') = '' OR e.project = t.project)
                    AND (t.key = e.key OR e.key = ANY(t.aliases))
                WINDOW owners AS (PARTITION BY e.repo, e.number, e.key, e.project)
            )
            SELECT DISTINCT repo, number, key, project, aliases, title FROM matched
            WHERE (matches = 1 OR (canonical_owner AND exact_matches = 1))
                AND key <> %s AND project = %s
            ORDER BY repo, number, key
            """, (Jsonb(edges), canonical, project),
        ).fetchall()
    for repo, number, key, board, aliases, title in rows:
        prs[repo, number]["related_tasks"].append(_card(key, board, aliases, title))


def _similar_tasks(history: ReviewHistory, graph: GraphStore, canonical: str, project: str) -> list[dict]:
    records, _, _ = graph.driver.execute_query(
        "MATCH (:Task {key:$key, project:$project})-[r:SIMILAR_TO {method:'rrf'}]->(n:Task {project:$project}) "
        "WHERE n.key <> $key AND r.rank > 0 AND r.score > 0 "
        "RETURN n.key AS key, r.rank AS rank, r.score AS score ORDER BY rank, key",
        key=canonical, project=project, routing_="r",
    )
    if not records:
        return []
    # После удаления карточки из индекса у пользователя уже нет страницы для перехода.
    with history.connection() as conn:
        targets = conn.execute(
            "SELECT key, aliases, title FROM tasks WHERE project = %s AND key = ANY(%s)",
            (project, [r["key"] for r in records]),
        ).fetchall()
    cards = {key: _card(key, project, aliases, title) for key, aliases, title in targets}
    return [{**cards[r["key"]], "rank": r["rank"], "score": r["score"]}
            for r in records if r["key"] in cards]


_PEER_LIMIT = 8


def _peer_prs(graph: GraphStore | None, prs: dict, selected: tuple[str, int],
              root: dict) -> tuple[list[dict], bool]:
    """Two PRs share an evidenced task. Semantic edges never participate in these paths."""
    via = {t["key"]: t for t in prs[selected]["related_tasks"]}
    peers = []
    for identity, pr in prs.items():
        if identity != selected:
            routes = [root, *(t for t in pr["related_tasks"] if t["key"] in via)]
            peers.append({k: pr[k] for k in ("repo", "number", "title", "url")} | {"via_tasks": routes})
    if graph is not None and via:
        # Other PRs of adjacent confirmed tasks may fall outside the starting card.
        records, _, _ = graph.driver.execute_query(
            "UNWIND $keys AS k MATCH (:Task {key:k, project:$project})-[:IMPLEMENTED_BY]->(p:PR) "
            "WHERE NOT (p.repo + '#' + toString(p.number) IN $known) "
            "WITH p.repo AS repo, p.number AS number, max(p.title) AS title, max(p.url) AS url, "
            "collect(DISTINCT k) AS shared "
            "RETURN repo, number, title, url, shared ORDER BY size(shared) DESC, repo, number DESC LIMIT $limit",
            keys=list(via), project=root["project"], known=[f"{r}#{n}" for r, n in prs],
            limit=_PEER_LIMIT + 1, routing_="r",
        )
        for row in records:
            try:
                repo = normalize_repo(row["repo"])
            except ValueError:
                continue
            number = row["number"]
            if type(number) is int and 1 <= number <= 2_147_483_647 and (repo, number) not in prs:
                peers.append({"repo": repo, "number": number, "title": row["title"],
                              "url": _verified_url(repo, number, row["url"]),
                              "via_tasks": [via[key] for key in sorted(row["shared"])]})
    peers.sort(key=lambda p: (-len(p["via_tasks"]), p["repo"], -p["number"]))
    return peers[:_PEER_LIMIT], len(peers) > _PEER_LIMIT


def list_task_reviews(history: ReviewHistory, graph: GraphStore | None, task: dict,
                      project: str, archive_repos: set[str] | None = None,
                      selected: tuple[str, int] | None = None):
    canonical = task["key"]
    codes = list(dict.fromkeys([canonical, *(task.get("aliases") or [])]))
    with history.connection() as conn:
        # brief_quality хранит ключ без project, граф тоже может содержать стабы
        # без project. Совпадающий в нескольких задачах код не доказывает связь.
        unique_codes = [row[0] for row in conn.execute(
            """
            SELECT code FROM unnest(%s::text[]) AS names(code)
            WHERE NOT EXISTS (
                SELECT 1 FROM tasks t WHERE (t.key, t.project) IS DISTINCT FROM (%s, %s)
                AND (lower(t.key) = lower(code) OR EXISTS (
                    SELECT 1 FROM unnest(t.aliases) alias WHERE lower(alias) = lower(code)
                ))
            )
            """, (codes, canonical, project),
        ).fetchall()]
        measured = conn.execute(
            "SELECT DISTINCT repo, pr_number FROM brief_quality WHERE task_key = ANY(%s)",
            (unique_codes,),
        ).fetchall()

    prs: dict[tuple[str, int], dict] = {}

    def add_pr(repo: str, number: int, url: str | None, source: str) -> None:
        if not isinstance(number, int) or not 1 <= number <= 2_147_483_647:
            return
        try:
            repo = normalize_repo(repo)
        except ValueError:
            return
        if archive_repos is not None and repo not in archive_repos:
            return
        pr = prs.setdefault((repo, number), {
            "repo": repo, "number": number, "url": None, "title": None, "sources": [], "runs": [], "related_tasks": [],
        })
        if source not in pr["sources"]:
            pr["sources"].append(source)
        if not pr["url"]:
            pr["url"] = _verified_url(repo, number, url)

    for repo, number, url in _description_prs(task.get("description") or ""):
        add_pr(repo, number, url, "description")
    graph_available = graph is not None
    if graph is not None:
        try:
            for row in _graph_prs(
                graph, canonical, unique_codes, project, archive=archive_repos is not None,
            ):
                add_pr(row["repo"], row["number"], row["url"], "graph")
                for proof in row["evidence"] or []:
                    source = proof.partition(":")[0]
                    if source in {"pr_title", "pr_body", "pr_branch", "review_task_key"}:
                        add_pr(row["repo"], row["number"], None, source)
        except Exception:
            log.warning("Не удалось прочитать связи PR из графа", exc_info=True)
            graph_available = False
    for repo, number in measured:
        add_pr(repo, number, None, "brief_quality")

    similar_tasks = []
    if graph_available:
        try:
            if prs:
                _read_neighbors(history, graph, prs, canonical, project)
            if archive_repos is None and project:
                similar_tasks = _similar_tasks(history, graph, canonical, project)
        except Exception:
            log.warning("Не удалось прочитать соседние задачи из графа", exc_info=True)
            graph_available = False

    if selected in prs:
        root = _card(canonical, project, task.get("aliases"), task.get("title"))
        try:
            peers, more = _peer_prs(graph if graph_available else None, prs, selected, root)
        except Exception:
            log.warning("Не удалось прочитать соседние PR из графа", exc_info=True)
            graph_available = False
            peers, more = _peer_prs(None, prs, selected, root)
        prs[selected].update(peer_prs=peers, peer_prs_more=more)

    if prs:
        repos, numbers = zip(*prs)
        with history.connection() as conn:
            rows = conn.execute(
                """
                SELECT p.repo, p.number, r.id, r.created_at, r.status, r.dry_run, count(f.id)
                FROM unnest(%s::text[], %s::int[]) AS p(repo, number)
                JOIN review_runs r ON r.repo = p.repo AND r.pr_number = p.number
                LEFT JOIN review_findings f ON f.run_id = r.id
                GROUP BY p.repo, p.number, r.id
                ORDER BY r.created_at DESC, r.id DESC
                """, (list(repos), list(numbers)),
            ).fetchall()
        for repo, number, run_id, created, status, dry_run, count in rows:
            prs[repo, number]["runs"].append({
                "id": run_id, "created_at": created, "status": status, "dry_run": dry_run, "findings_count": count,
            })
    return {
        "project": project,
        "key": canonical,
        "graph_available": graph_available,
        "similar_tasks": similar_tasks,
        "prs": sorted(prs.values(), key=lambda p: (p["repo"], -p["number"])),
    }
