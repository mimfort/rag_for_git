"""Связанные PR задачи и история их прогонов из локальных индексов."""
from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Query

from reviewer.config.settings import Settings
from reviewer.graph.store import GraphStore
from reviewer.services.repo_id import normalize_repo
from reviewer.tasks.pr_backlink import parse_pr_url
from reviewer.web.history import ReviewHistory
from reviewer.web.task_browser import read_task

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


def _description_prs(description: str) -> Iterator[tuple[str, int, str]]:
    for match in _PR_URL.finditer(description or ""):
        url = match.group()
        target = _pr_target(url)
        if target:
            yield f"{target.owner}/{target.repo}", target.number, url


def _graph_prs(graph: GraphStore, canonical: str, codes: list[str], project: str):
    # publish_review может записать ребро на стаб с ключом-алиасом без project.
    # Его присоединяем, только если в Postgres этот код однозначен среди всех задач.
    records, _, _ = graph.driver.execute_query(
        "UNWIND $keys AS k "
        "MATCH (t:Task {key:k})-[:IMPLEMENTED_BY]->(p:PR) "
        "WHERE (t.key = $canonical AND t.project = $project) OR "
        "(t.key IN $codes AND (coalesce(t.project, '') = '' OR t.project = $project)) "
        "RETURN DISTINCT p.repo AS repo, p.number AS number, p.url AS url",
        keys=list(dict.fromkeys([canonical, *codes])), canonical=canonical,
        codes=codes, project=project, routing_="r",
    )
    return [(r["repo"], r["number"], r["url"]) for r in records]


def _list_reviews(history: ReviewHistory, graph: GraphStore | None, key: str, project: str):
    task = read_task(history, key, project)
    canonical = task["key"]
    codes = list(dict.fromkeys([canonical, *(task.get("aliases") or [])]))
    with history.connection() as conn:
        # brief_quality хранит ключ без project, граф тоже может содержать стабы
        # без project. Совпадающий в нескольких задачах код не доказывает связь.
        unique_codes = [row[0] for row in conn.execute(
            """
            SELECT code FROM unnest(%s::text[]) AS names(code)
            WHERE NOT EXISTS (
                SELECT 1 FROM tasks t WHERE t.key <> %s
                AND (lower(t.key) = lower(code) OR EXISTS (
                    SELECT 1 FROM unnest(t.aliases) alias WHERE lower(alias) = lower(code)
                ))
            )
            """, (codes, canonical),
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
        pr = prs.setdefault((repo, number), {
            "repo": repo, "number": number, "url": None, "sources": [], "runs": [],
        })
        if source not in pr["sources"]:
            pr["sources"].append(source)
        if not pr["url"] and url and _PR_URL.fullmatch(url):
            target = _pr_target(url)
            if (target and target.number == number
                    and f"{target.owner}/{target.repo}".lower() == repo):
                pr["url"] = url

    for repo, number, url in _description_prs(task.get("description") or ""):
        add_pr(repo, number, url, "description")
    graph_available = graph is not None
    if graph is not None:
        try:
            for repo, number, url in _graph_prs(graph, canonical, unique_codes, project):
                add_pr(repo, number, url, "graph")
        except Exception:
            log.warning("Не удалось прочитать связи PR из графа", exc_info=True)
            graph_available = False
    for repo, number in measured:
        add_pr(repo, number, None, "brief_quality")

    if prs:
        repos, numbers = zip(*prs)
        with history.connection() as conn:
            rows = conn.execute(
                """
                SELECT p.repo, p.number, r.id, r.created_at, r.status, count(f.id)
                FROM unnest(%s::text[], %s::int[]) AS p(repo, number)
                JOIN review_runs r ON r.repo = p.repo AND r.pr_number = p.number
                LEFT JOIN review_findings f ON f.run_id = r.id
                GROUP BY p.repo, p.number, r.id
                ORDER BY r.created_at DESC, r.id DESC
                """, (list(repos), list(numbers)),
            ).fetchall()
        for repo, number, run_id, created, status, count in rows:
            prs[repo, number]["runs"].append({
                "id": run_id, "created_at": created, "status": status, "findings_count": count,
            })
    return {
        "project": project,
        "key": canonical,
        "graph_available": graph_available,
        "prs": sorted(prs.values(), key=lambda p: (p["repo"], -p["number"])),
    }


def make_task_reviews_router(history: ReviewHistory, settings: Settings) -> APIRouter:
    """Роутер наследует авторизацию родителя; Neo4j не нужен для чтения истории."""
    graph: GraphStore | None = None

    @asynccontextmanager
    async def lifespan(app):
        nonlocal graph
        try:
            graph = GraphStore(
                settings.neo4j_uri, settings.neo4j_user, settings.neo4j_password,
                connection_timeout=settings.neo4j_connection_timeout,
                acquisition_timeout=settings.neo4j_acquisition_timeout,
                # Граф дополняет уже доступные данные Postgres. При сбое
                # сразу отдаём их, не заставляя карточку ждать backoff драйвера.
                max_retry_time=0,
            )
        except Exception:
            log.warning("Не удалось открыть драйвер графа задач", exc_info=True)
        try:
            yield
        finally:
            if graph is not None:
                graph.close()
                graph = None

    router = APIRouter(lifespan=lifespan)

    @router.get("/api/task-reviews")
    def list_task_reviews(key: str = Query(min_length=1, max_length=256),
                          project: str = Query(max_length=256)):
        try:
            return _list_reviews(history, graph, key, project)
        except HTTPException:
            raise
        except Exception as exc:
            log.exception("Не удалось прочитать историю ревью задачи")
            raise HTTPException(503, detail="История ревью недоступна") from exc

    return router
