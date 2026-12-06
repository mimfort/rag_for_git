"""Каталог из регистраций, истории и проверяемых привязок карточек."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import logging
import re

from neo4j import Query
from psycopg.types.json import Jsonb

from reviewer.graph.store import GraphStore
from reviewer.services.repo_id import normalize_repo
from reviewer.services.brief_quality import _brief_name_pattern
from reviewer.web.task_briefs import ProjectClone, brief_filenames
from reviewer.web_repo_projects import web_board_projects


@dataclass
class Repository:
    sources: set[str]
    projects: set[str]
    # Канонические ключи из ссылок на PR и измерений. Они не присоединяют всю доску.
    task_keys: set[str]
    clone_path: str | None = None
    clone: ProjectClone | None = None
    run_count: int = 0


def _graph_edges(graph: GraphStore | None) -> list:
    if graph is None:
        return []
    query = Query("""
        MATCH (t:Task)-[:IMPLEMENTED_BY]->(pr:PR)
        RETURN DISTINCT t.key AS key, coalesce(t.project, '') AS project, pr.repo AS repo
        """, timeout=3)
    try:
        records, _, _ = graph.driver.execute_query(query, routing_="r")
    except Exception as exc:
        # Не выводим URI, credentials или данные запросов в диагностику.
        logging.getLogger(__name__).debug("Граф недоступен при чтении каталога: %s", type(exc).__name__)
        return []
    return [dict(row) for row in records if row["repo"] and row["key"]]


def build_catalog(rows: Callable, registered: tuple, clone_for: Callable,
                  graph: GraphStore | None = None) -> dict[str, Repository]:
    from reviewer.web.task_reviews import _description_prs

    repos = {}

    def add(name: str, source: str) -> Repository | None:
        try:
            name = normalize_repo(name)
        except ValueError:
            return None
        record = repos.setdefault(name, Repository(set(), set(), set()))
        record.sources.add(source)
        return record

    for repo, path in registered:
        record = add(repo, "clone_registry")
        if record and (clone := clone_for(repo, path)):
            record.projects.add(clone.project)
            record.clone_path = path
            record.clone = clone

    for repo, in rows("SELECT DISTINCT repo FROM repo_vcs"):
        add(repo, "vcs")
    for repo, in rows("SELECT DISTINCT repo FROM index_meta WHERE ref = 'base' OR starts_with(ref, 'base:')"):
        add(repo, "index")
    for repo, count in rows("SELECT repo, count(*) FROM review_runs GROUP BY repo"):
        if (record := add(repo, "reviews")):
            record.run_count += count
    for repo, in rows("SELECT DISTINCT repo FROM brief_quality"):
        add(repo, "brief_quality")

    # brief_quality хранит task_key без project. Название допустимо только при
    # единственном владельце среди всех досок, в том числе при совпадении с алиасом.
    for repo, key in rows("""
        WITH names AS (
            SELECT lower(name) AS code, min(t.key) AS task_key FROM tasks t
            CROSS JOIN LATERAL unnest(array_prepend(t.key, t.aliases)) n(name)
            GROUP BY lower(name) HAVING count(DISTINCT t.id) = 1
        )
        SELECT DISTINCT b.repo, n.task_key FROM brief_quality b
        JOIN names n ON lower(b.task_key) = n.code
    """):
        if (record := add(repo, "brief_quality")):
            record.task_keys.add(key)

    for key, description in rows("""
        SELECT key, description FROM tasks WHERE strpos(description, '/pull/') > 0
            OR strpos(description, '/-/merge_requests/') > 0
    """):
        for repo, _, _ in _description_prs(description):
            if (record := add(repo, "task_pr")):
                record.task_keys.add(key)

    # Для старых узлов графа без project требуется глобально однозначное имя.
    # У новых узлов явный project ограничивает поиск карточки этой доской.
    edges = _graph_edges(graph)
    if edges:
        for edge in edges:
            add(edge["repo"], "graph")
        for repo, key in rows("""
            SELECT edge.repo, min(t.key) FROM jsonb_to_recordset(%(edges)s)
                AS edge(repo text, key text, project text)
            JOIN tasks t ON (edge.project = '' OR t.project = edge.project)
                AND (lower(t.key) = lower(edge.key) OR EXISTS (
                    SELECT 1 FROM unnest(t.aliases) alias WHERE lower(alias) = lower(edge.key)
                ))
            GROUP BY edge.repo, edge.key, edge.project HAVING count(DISTINCT t.id) = 1
        """, {"edges": Jsonb(edges)}):
            if (record := add(repo, "graph")):
                record.task_keys.add(key)

    for repo, project in web_board_projects(list(repos)).items():
        record = repos[repo]
        if not record.projects or project in record.projects:
            record.projects.add(project)
            record.sources.add("config")
    return repos


def repository_rows(catalog: dict[str, Repository], task_totals: list, task_projects: list,
                    extra_counts: dict[str, int]) -> list:
    counts = dict(task_totals)
    projects = dict(task_projects)
    result = []
    for repo, record in catalog.items():
        total = sum(counts.get(p, 0) for p in record.projects)
        total += sum(key in projects and projects[key] not in record.projects for key in record.task_keys)
        result.append({"repo": repo, "projects": sorted(record.projects),
                       "clone_available": record.clone_path is not None, "task_count": total,
                       "brief_only_count": extra_counts.get(repo, 0),
                       "run_count": record.run_count, "sources": sorted(record.sources)})
    return sorted(result, key=lambda row: (not (row["task_count"] or row["brief_only_count"]), not row["run_count"],
                                           -row["task_count"], -row["run_count"], row["repo"]))

# Те же границы ключа, что у brief_quality._brief_name_pattern. Ищем в именах
# подстроки только подходящей длины: один обход файлов на проект, без декартова
# произведения всех ключей доски и всех файлов архива.
_BREAK = re.compile(r"[^A-Za-z0-9]", re.IGNORECASE)


@dataclass
class BriefIndex:
    # Репозитории с успешно прочитанным каталогом, даже если брифов в них нет.
    confirmed: dict[str, set[str]] = field(default_factory=dict)
    # Отсутствующая в tasks карточка: (project, key) → repo → доказанные имена.
    additional: dict[tuple[str, str], dict[str, set[str]]] = field(default_factory=dict)


def build_brief_index(rows: Callable, catalog: dict[str, Repository]) -> BriefIndex:
    result = BriefIndex()
    projects = sorted({entry.clone.project for entry in catalog.values() if entry.clone})
    if not projects:
        return result
    # Канонический владелец приоритетнее алиасов. NULL резервирует неоднозначное
    # имя: оно не даёт показывать чужой бриф и порождать отдельную карточку из файла.
    keys = rows("""
        SELECT project, lower(name), CASE WHEN count(DISTINCT key) = 1 OR
            count(DISTINCT key) FILTER (WHERE lower(key) = lower(name)) = 1
            THEN coalesce(min(key) FILTER (WHERE lower(key) = lower(name)), min(key)) END
        FROM tasks CROSS JOIN LATERAL unnest(array_prepend(key, aliases)) AS names(name)
        WHERE project = ANY(%(projects)s::text[]) AND name <> ''
        GROUP BY project, lower(name)
    """, {"projects": projects})
    owners = {project: {} for project in projects}
    for project, code, key in keys:
        owners[project][code] = key

    for repo, entry in catalog.items():
        clone = entry.clone
        if not clone:
            continue
        try:
            filenames = brief_filenames(clone)
        except (OSError, ValueError):
            continue
        codes = owners[clone.project]
        sizes = {len(code) for code in codes}
        ascii_codes = all(code.isascii() for code in codes)
        present = result.confirmed[repo] = set()
        project_code = re.compile(
            rf"(?<![A-Za-z0-9]){re.escape(clone.project)}-([0-9]+)(?![A-Za-z0-9])", re.I)
        for filename in filenames:
            # Основной быстрый путь — ASCII. Для Unicode сохраняем в точности
            # сравнение IGNORECASE, принятое при выборе файла отдельной карточки.
            if filename.isascii() and ascii_codes:
                name = filename.lower()
                separators = {m.start() for m in _BREAK.finditer(name)}
                ends = separators | {len(name)}
                matches = {name[start:start + size] for start in [0, *(pos + 1 for pos in separators)]
                           for size in sizes if start + size in ends}
                claimed = matches.intersection(codes)
            else:
                claimed = {code for code in codes if _brief_name_pattern(code).search(filename)}
            if claimed:
                present.update(codes[code] for code in claimed if codes[code] is not None)
                continue
            numbers = set(project_code.findall(filename))
            if len(numbers) == 1:
                key = f"{clone.project}-{numbers.pop()}"
                locations = result.additional.setdefault((clone.project, key), {})
                locations.setdefault(repo, set()).add(filename)
    return result
