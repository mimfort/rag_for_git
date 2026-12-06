"""Чтение карточек задач из локального индекса и связанных с проектом брифов."""
from __future__ import annotations

import logging
import os
import time
from functools import lru_cache

from fastapi import APIRouter, HTTPException, Query
from psycopg import OperationalError
from psycopg.errors import UndefinedTable

from reviewer.config.settings import Settings
from reviewer.web.history import ReviewHistory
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
            "project": project, "url": url}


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
    router = APIRouter(prefix="/api/tasks")
    settings = settings or Settings()

    # При наборе поискового запроса набор проектов тот же. Кэшируем только
    # соответствие repo → project, без Git-объектов и пользовательских текстов.
    @lru_cache(maxsize=1)
    def catalog(registered: tuple, cwd: str, time_bucket: int) -> dict:
        return {repo: (clone.project, path) for repo, path in registered
                if (clone := _clone(repo, path, settings))}

    def projects() -> dict:
        records = _rows(history, "SELECT repo, path FROM repo_clone ORDER BY repo")
        return catalog(tuple(records), os.getcwd(), int(time.monotonic() // 10))

    @router.get("")
    def search_tasks(q: str = Query("", max_length=256),
                     project: str | None = Query(None, max_length=256),
                     limit: int = Query(50, ge=1, le=200)) -> dict:
        q = q.strip()
        rows = _rows(history, f"""
            SELECT {_FIELDS} FROM tasks
            WHERE (%(project)s::text IS NULL OR project = %(project)s) AND (
                %(q)s = '' OR strpos(lower(title), lower(%(q)s)) > 0
                OR strpos(lower(key), lower(%(q)s)) > 0 OR EXISTS (
                    SELECT 1 FROM unnest(aliases) a WHERE strpos(lower(a), lower(%(q)s)) > 0
                )
            )
            ORDER BY (lower(key) = lower(%(q)s) OR EXISTS (
                SELECT 1 FROM unnest(aliases) a WHERE lower(a) = lower(%(q)s)
            )) DESC, id DESC
            LIMIT %(limit)s
        """, {"q": q, "project": project, "limit": limit})
        clones = projects() if rows else {}
        tasks = [_task(row) for row in rows]
        for task in tasks:
            task["repos"] = [r for r, (p, _) in clones.items() if p == task["project"]]
        return {"tasks": tasks, "limit": limit}

    def detail(key: str, project: str, repo: str | None,
               citation: int | None = None, version: str | None = None) -> dict:
        task = read_task(history, key, project)
        clones = {r: path for r, (p, path) in projects().items() if p == project}
        if repo is not None and repo not in clones:
            raise HTTPException(404, "Репозиторий не зарегистрирован для проекта задачи.")
        if repo is None:
            preferred = settings.default_repo.strip().lower()
            if preferred in clones:
                repo = preferred
            elif len(clones) == 1:
                repo = next(iter(clones))
        if repo is not None:
            # Перед чтением файлов заново проверяем реальный клон и проект.
            clone = _clone(repo, clones[repo], settings)
            if not clone or clone.project != project:
                raise HTTPException(404, "Клон репозитория перестал быть доступен для проекта.")
            keys = _brief_keys(history, task["key"], project)
            brief = read_brief(clone, keys, citation, version)
            if citation is not None:
                return brief
        elif citation is not None:
            raise HTTPException(409, "Для чтения кода выберите репозиторий задачи.")
        elif clones:
            brief = empty_brief("select_repo", "Выберите репозиторий брифа.")
        else:
            brief = empty_brief("unavailable", "Для проекта недоступен зарегистрированный клон.")
        return {"task": task, "repo": repo, "repos": list(clones), "brief": brief}

    @router.get("/{key}")
    def get_task(key: str, project: str = Query(..., max_length=256),
                 repo: str | None = Query(None, max_length=512)) -> dict:
        return detail(key, project, repo)

    @router.get("/{key}/citations/{citation_id}")
    def get_citation(key: str, citation_id: int, project: str = Query(..., max_length=256),
                     repo: str = Query(..., max_length=512),
                     version: str = Query(..., min_length=64, max_length=64)) -> dict:
        return detail(key, project, repo, citation_id, version)

    return router
