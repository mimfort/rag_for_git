"""Явные проектные привязки репозиториев для host и web-контейнера."""
from __future__ import annotations

import json
import os

from reviewer.config.layers import home_repo_path, resolve_policy_data
from reviewer.services.repo_id import normalize_repo

BOARD_PROJECTS_ENV = "REVIEWER_WEB_BOARD_PROJECTS"


def configured_board_projects(repos: list[str]) -> dict[str, str]:
    """Прочитать только явно заданный per-repo проект доски (без credentials)."""
    result = {}
    for value in repos:
        try:
            repo = normalize_repo(value)
            if not home_repo_path(repo).is_file():
                continue
            data, meta = resolve_policy_data(repo, "HEAD", lambda _: None)
        except (OSError, ValueError):
            continue
        board = data.get("task_board")
        if (meta.sources.get("task_board") == f"home:repos/{repo}.yml"
            and isinstance(board, dict) and isinstance(project := board.get("project"), str)
            and project.strip()):
            result[repo] = project
    return result


def web_board_projects(repos: list[str]) -> dict[str, str]:
    raw = os.getenv(BOARD_PROJECTS_ENV)
    if raw is None:
        return configured_board_projects(repos)
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("Некорректная конфигурация проектов доски.")
    return {repo: data[repo] for repo in repos
            if isinstance(data.get(repo), str) and data[repo].strip()}
