"""Чтение карточек задач из локального индекса и связанных с проектом брифов."""
from __future__ import annotations

import logging
from collections import Counter
import os
import re
import time
from contextlib import asynccontextmanager
from threading import Lock

from fastapi import APIRouter, HTTPException, Query
from psycopg import OperationalError
from psycopg.errors import UndefinedTable
from psycopg.types.json import Jsonb

from reviewer.config.settings import Settings
from reviewer.graph.store import GraphStore
from reviewer.web.history import ReviewHistory
from reviewer.web.task_reviews import list_task_reviews
from reviewer.web.task_repositories import BriefIndex, Repository, build_brief_index, build_catalog, repository_rows
from reviewer.web.task_briefs import ProjectClone, empty_brief, project_clone, read_brief

log = logging.getLogger(__name__)

_FIELDS = "key, aliases, title, status, project, url"


def _rows(history: ReviewHistory, query: str, args: dict | None = None) -> list:
    try:
        with history.connection() as conn:
            return conn.execute(query, args).fetchall()
    except UndefinedTable:
        # Новый деплой до первой индексации. Просмотр не создаёт таблицы.
        return []
    except OperationalError as exc:
        log.warning("Хранилище задач недоступно", exc_info=True)
        raise HTTPException(503, "Хранилище задач недоступно.") from exc


def _task(row: tuple) -> dict:
    key, aliases, title, status, project, url = row[:6]
    return {"key": key, "aliases": aliases or [], "title": title, "status": status,
            "project": project, "url": url, "origin": "index"}


def read_task(history: ReviewHistory, key: str, project: str) -> dict:
    rows = _rows(history, f"""
        SELECT {_FIELDS}, description FROM tasks
        WHERE project = %(project)s AND (
            lower(key) = lower(%(key)s) OR EXISTS (
                SELECT 1 FROM unnest(aliases) a WHERE lower(a) = lower(%(key)s)
            )
        )
        ORDER BY (key = %(key)s) DESC, (lower(key) = lower(%(key)s)) DESC, id LIMIT 2
    """, {"key": key, "project": project})
    if not rows:
        raise HTTPException(404, "Задача не найдена в указанном проекте.")
    if (len(rows) > 1 and rows[0][0] != key
        and (rows[0][0].lower() != key.lower() or rows[1][0].lower() == key.lower())):
        raise HTTPException(409, "Алиас неоднозначен. Выберите канонический ключ задачи.")
    return {**_task(rows[0]), "description": rows[0][6]}


def _brief_keys(history: ReviewHistory, key: str, project: str) -> list[str]:
    """Имена для поиска файла без учёта регистра в пределах проекта.

    Канонический ключ принадлежит своей карточке, даже когда его записали
    другой карточке как алиас. Алиас без канонического владельца должен
    принадлежать ровно одной карточке.
    """
    rows = _rows(history, """
        SELECT DISTINCT name FROM tasks owner
        CROSS JOIN LATERAL unnest(array_prepend(owner.key, owner.aliases)) AS names(name)
        WHERE owner.project = %(project)s AND owner.key = %(key)s AND NOT EXISTS (
            SELECT 1 FROM tasks other WHERE other.project = owner.project AND other.id <> owner.id
            AND (lower(other.key) = lower(name) OR (
                lower(owner.key) <> lower(name) AND EXISTS (
                    SELECT 1 FROM unnest(other.aliases) alias WHERE lower(alias) = lower(name)
                )
            ))
        )
    """, {"key": key, "project": project})
    return [row[0] for row in rows]


def _clone(repo: str, path: str, settings: Settings) -> ProjectClone | None:
    try:
        return project_clone(repo, path, settings)
    except (ValueError, OSError):
        log.warning("Не удалось прочитать конфигурацию проекта %s", repo, exc_info=True)
        return None


def make_task_router(history: ReviewHistory, settings: Settings | None = None) -> APIRouter:
    """Роутер включается в общий /api за той же проверкой доступа, что и история."""
    settings = settings or Settings()
    graph: GraphStore | None = None

    @asynccontextmanager
    async def lifespan(app):
        nonlocal graph
        try:
            graph = GraphStore(settings.neo4j_uri, settings.neo4j_user, settings.neo4j_password,
                               connection_timeout=min(settings.neo4j_connection_timeout, 2),
                               acquisition_timeout=min(settings.neo4j_acquisition_timeout, 2),
                               max_retry_time=0)
        except Exception as exc:
            log.debug("Граф недоступен для каталога: %s", type(exc).__name__)
        try:
            yield
        finally:
            if graph is not None:
                graph.close()
                graph = None

    router = APIRouter(lifespan=lifespan)
    tasks_router = APIRouter(prefix="/api/tasks")

    # Набор свидетельств общий для ввода запроса и обхода страниц. Хостовые
    # пути остаются на сервере; перед чтением файла клон проверяется заново.
    catalog_lock = Lock()
    cache_key = None
    expires = 0.0
    catalog: dict[str, Repository] = {}
    brief_index: BriefIndex | None = None

    def sources(*, include_files: bool = False):
        nonlocal cache_key, expires, catalog, brief_index
        registered = tuple(_rows(history, "SELECT repo, path FROM repo_clone ORDER BY repo"))
        signature = (registered, os.getcwd())

        def rows(query, args=None):
            return _rows(history, query, args)

        # Главная загружает несколько панелей параллельно. Общий снимок собирает
        # один запрос; другие потоки переиспользуют результат на протяжении TTL.
        with catalog_lock:
            if signature != cache_key or time.monotonic() >= expires:
                catalog = build_catalog(rows, registered, lambda r, p: _clone(r, p, settings), graph)
                cache_key = signature
                expires = time.monotonic() + 10
                brief_index = None
            if include_files and brief_index is None:
                brief_index = build_brief_index(rows, catalog)
                expires = time.monotonic() + 10
            return catalog, brief_index or BriefIndex()

    @tasks_router.get("/repositories")
    def list_repositories(project: str | None = Query(None, max_length=256),
                          repo: str | None = Query(None, max_length=512)) -> dict:
        if project is not None:
            # Прямая ссылка на старую задачу с буквальным ключом 'repositories'.
            return detail("repositories", project, repo)
        entries, files = sources(include_files=True)
        totals = _rows(history, "SELECT project, count(*) FROM tasks GROUP BY project")
        keys = sorted({key for entry in entries.values() for key in entry.task_keys})
        direct = (_rows(history, "SELECT key, project FROM tasks WHERE key = ANY(%(keys)s)",
                        {"keys": keys}) if keys else [])
        extra_counts = Counter(r for locations in files.additional.values() for r in locations)
        return {"repositories": repository_rows(entries, totals, direct, extra_counts)}

    @tasks_router.get("")
    def search_tasks(q: str = Query("", max_length=256),
                     project: str | None = Query(None, max_length=256),
                     repo: str | None = Query(None, max_length=512),
                     with_brief: bool = False,
                     offset: int = Query(0, ge=0),
                     limit: int = Query(50, ge=1, le=200)) -> dict:
        q = q.strip()
        records, briefs = sources(include_files=True)
        files = briefs.confirmed
        if repo is not None:
            repo = repo.strip().lower()
        scope = records.get(repo) if repo is not None else None
        available = set()
        if with_brief:
            available = (files.get(repo, set()) if repo is not None
                         else set().union(*files.values()))
        extras = [{"project": p, "key": k, "filename": max(
                    name for r, names in locations.items() if repo is None or r == repo for name in names)}
                  for (p, k), locations in briefs.additional.items()
                  if (repo is None or repo in locations) and (project is None or p == project)]
        rows = _rows(history, f"""
            WITH candidates AS (
                SELECT {_FIELDS}, id, 'index' AS origin, '' AS filename FROM tasks
                WHERE (%(project)s::text IS NULL OR project = %(project)s)
                    AND (NOT %(with_brief)s OR key = ANY(%(available)s::text[])) AND
                    (%(all_repos)s OR project = ANY(%(boards)s::text[]) OR key = ANY(%(codes)s::text[]))
                UNION ALL
                SELECT e.key, ARRAY[]::text[], 'Бриф ' || e.key, NULL, e.project, NULL,
                       NULL, 'brief', e.filename
                FROM jsonb_to_recordset(%(extras)s) AS e(project text, key text, filename text)
                WHERE NOT EXISTS (
                    SELECT 1 FROM tasks t WHERE t.project = e.project AND
                    (lower(t.key) = lower(e.key) OR EXISTS (
                        SELECT 1 FROM unnest(t.aliases) a WHERE lower(a) = lower(e.key)
                    ))
                )
            ), matched AS (
                SELECT *, (lower(key) = lower(%(q)s) OR EXISTS (
                    SELECT 1 FROM unnest(aliases) a WHERE lower(a) = lower(%(q)s)
                )) AS exact FROM candidates
                WHERE %(q)s = '' OR strpos(lower(title), lower(%(q)s)) > 0
                    OR strpos(lower(key), lower(%(q)s)) > 0 OR EXISTS (
                        SELECT 1 FROM unnest(aliases) a WHERE strpos(lower(a), lower(%(q)s)) > 0
                    )
            )
            SELECT {_FIELDS}, n.total, page.origin FROM (SELECT count(*) AS total FROM matched) n
            LEFT JOIN (
                SELECT * FROM matched ORDER BY exact DESC, id DESC NULLS LAST, filename DESC, project, key
                LIMIT %(limit)s OFFSET %(offset)s
            ) page ON TRUE ORDER BY page.exact DESC, page.id DESC NULLS LAST, page.filename DESC, project, key
        """, {"q": q, "project": project, "limit": limit, "offset": offset,
              "with_brief": with_brief, "available": sorted(available), "extras": Jsonb(extras),
              "all_repos": repo is None, "boards": sorted(scope.projects) if scope else [],
              "codes": sorted(scope.task_keys) if scope else []})
        tasks = []
        for row in rows:
            if row[0] is None:
                continue
            task = _task(row)
            tasks.append(task)
            if row[7] == "brief":
                task.update(origin="brief", has_brief=True,
                            repos=sorted(briefs.additional[task["project"], task["key"]]))
                continue
            task["repos"] = sorted(r for r, entry in records.items()
                                   if task["project"] in entry.projects or task["key"] in entry.task_keys)
            applicable = [repo] if repo is not None else task["repos"]
            if any(task["key"] in files.get(r, ()) for r in applicable):
                task["has_brief"] = True
            elif applicable and all(r in files and records[r].clone.project == task["project"]
                                    for r in applicable):
                task["has_brief"] = False
            else:
                task["has_brief"] = None
        total = rows[0][6] if rows else 0
        return {"tasks": tasks, "limit": limit, "offset": offset, "total": total,
                "has_more": offset + len(tasks) < total}

    def resolve(key: str, project: str, repo: str | None):
        locations = None
        try:
            task = read_task(history, key, project)
        except HTTPException as exc:
            if exc.status_code != 404 or not project or not re.fullmatch(
                re.escape(project) + r"-[0-9]+", key, re.IGNORECASE
            ):
                raise
            records, briefs = sources(include_files=True)
            match = next(((k, by_repo) for (p, k), by_repo in briefs.additional.items()
                          if p == project and k.lower() == key.lower()), None)
            if not match:
                raise
            key, locations = match
            task = {"key": key, "project": project, "title": f"Бриф {key}", "aliases": [],
                    "url": None, "status": None, "description": "", "origin": "brief"}
            clones = {r: records[r] for r in locations}
        else:
            records, _ = sources()
            clones = {r: entry for r, entry in records.items()
                      if project in entry.projects or task["key"] in entry.task_keys}
        if repo is not None:
            repo = repo.strip().lower()
        if repo is not None and repo not in clones:
            raise HTTPException(404, "Репозиторий не зарегистрирован для проекта задачи.")
        return task, clones, locations, repo

    def detail(key: str, project: str, repo: str | None,
               citation: int | None = None, version: str | None = None) -> dict:
        task, clones, locations, repo = resolve(key, project, repo)
        if repo is None:
            preferred = settings.default_repo.strip().lower()
            if preferred in clones:
                repo = preferred
            elif len(clones) == 1:
                repo = next(iter(clones))
        if repo is not None:
            # Перед чтением файлов заново проверяем реальный клон и проект.
            path = clones[repo].clone_path
            clone = _clone(repo, path, settings) if path else None
            if clone and clone.project == project:
                if locations is None:
                    keys = _brief_keys(history, task["key"], project)
                    brief = read_brief(clone, keys, citation, version)
                else:
                    brief = read_brief(clone, [task["key"]], citation, version, filenames=locations[repo])
                    if citation is None and brief.get("text"):
                        from reviewer.metrics.brief_quality.briefs import _fenced_lines
                        task["title"] = next((line[2:].strip() for line, fenced in _fenced_lines(brief["text"])
                                              if not fenced and line.startswith("# ") and line[2:].strip()),
                                             task["title"])
                if citation is not None:
                    return brief
            elif citation is not None:
                raise HTTPException(404, "Для чтения кода недоступен клон проекта.")
            else:
                brief = empty_brief("unavailable", "Для чтения брифа нужен доступ к клону проекта.")
        elif citation is not None:
            raise HTTPException(409, "Для чтения кода выберите репозиторий задачи.")
        elif clones:
            brief = empty_brief("select_repo", "Выберите репозиторий брифа.")
        else:
            brief = empty_brief("unavailable", "Для проекта недоступен зарегистрированный клон.")
        return {"task": task, "repo": repo, "repos": list(clones), "brief": brief}

    @tasks_router.get("/{key}")
    def get_task(key: str, project: str = Query(..., max_length=256),
                 repo: str | None = Query(None, max_length=512)) -> dict:
        return detail(key, project, repo)

    @tasks_router.get("/{key}/citations/{citation_id}")
    def get_citation(key: str, citation_id: int, project: str = Query(..., max_length=256),
                     repo: str = Query(..., max_length=512),
                     version: str = Query(..., min_length=64, max_length=64)) -> dict:
        return detail(key, project, repo, citation_id, version)

    router.include_router(tasks_router)

    @router.get("/api/task-reviews")
    def reviews(key: str = Query(min_length=1, max_length=256),
                project: str = Query(max_length=256), repo: str | None = Query(None, max_length=512),
                peer_repo: str | None = Query(None, min_length=1, max_length=512),
                peer_pr: int | None = Query(None, ge=1, le=2_147_483_647)):
        if (peer_repo is None) != (peer_pr is None):
            raise HTTPException(422, "Для выбора PR укажите его репозиторий и номер.")
        selected = (peer_repo.strip().lower(), peer_pr) if peer_repo is not None else None
        try:
            task, _, locations, repo = resolve(key, project, repo)
            archive_repos = ({repo} if repo else set(locations)) if locations else None
            return list_task_reviews(history, graph, task, project, archive_repos, selected)
        except HTTPException:
            raise
        except Exception as exc:
            log.exception("Не удалось прочитать историю ревью задачи")
            raise HTTPException(503, detail="История ревью недоступна") from exc

    return router
