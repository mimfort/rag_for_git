"""Метаданные представления команд интерактивного launcher."""

from __future__ import annotations

from reviewer.launcher.models import (
    CommandPresentation,
    Effect,
    ParameterPresentation,
    ParamSection,
)

COMMAND_PRESENTATION = {
    ("sync-tasks",): CommandPresentation(
        summary="Синхронизировать задачи и связи RRF",
        details="Читает доску репозитория и обновляет локальные задачи, их векторы и граф похожих карточек.",
        effects=(Effect.READ, Effect.NETWORK, Effect.WRITE),
        scenarios=("Обновление задач с доски", "Поиск близких по смыслу задач"),
        keywords=("sync", "синхронизация", "задачи", "rrf", "neo4j"),
    ),
    ("backfill-task-prs",): CommandPresentation(
        summary="Восстановить связи задач с PR",
        details=(
            "Сопоставляет метаданные PR из JSON с карточками проекта. "
            "Показывает найденные связи, а с --apply сохраняет их в Neo4j. "
            "Параметр --board разрешает прочитать недостающие карточки из трекера."
        ),
        effects=(Effect.READ, Effect.NETWORK, Effect.WRITE),
        scenarios=("Восстановление истории проекта",),
        keywords=("задачи", "граф", "PR", "Neo4j", "GitHub"),
    ),
    ("brief-provenance",): CommandPresentation(
        summary="Перепроверить ссылки сохранённого брифа",
        details=(
            "Сверяет ссылки с HEAD локального клона. Запись только при заданных "
            "--indexed-sha, --repo и --branch. В этом режиме команда добавляет "
            "метаданные исходного снимка в бриф."
        ),
        effects=(Effect.READ, Effect.WRITE),
        scenarios=("Перед повторным использованием брифа", "После сохранения проверенного брифа"),
        keywords=("brief", "solve-task", "git", "provenance", "ссылки", "снимок"),
    ),
    ("check",): CommandPresentation(
        summary="Проверить окружение",
        details="Проверяет ключи, хранилища, VCS и настроенные доски без изменения данных.",
        effects=(Effect.READ, Effect.NETWORK),
        scenarios=("После установки", "После изменения .env"),
        keywords=("health", "диагностика", "доступы"),
    ),
    ("config", "migrate"): CommandPresentation(
        summary="Перенести policy в домашний слой",
        details=(
            "Атомарно копирует committed .review.yml в repository-scoped home config; "
            "при конфликте ничего не перезаписывает."
        ),
        effects=(Effect.READ, Effect.NETWORK, Effect.WRITE),
        scenarios=("Переход на home config",),
        keywords=("config", "migration", "policy"),
    ),
    ("config", "show"): CommandPresentation(
        summary="Показать effective repository policy",
        details=(
            "Показывает публичные effective values, источники слоёв и затенённые ключи "
            "без раскрытия credentials."
        ),
        effects=(Effect.READ, Effect.NETWORK),
        scenarios=("Диагностика repository policy",),
        keywords=("config", "policy", "provenance"),
    ),
    ("gc",): CommandPresentation(
        summary="Очистить осиротевшие overlay",
        details="Удаляет только overlay без живой review session и просроченные сессии.",
        effects=(Effect.DESTRUCTIVE,),
        scenarios=("После прерванных ревью",),
        keywords=("cleanup", "sessions", "overlay"),
    ),
    ("index",): CommandPresentation(
        summary="Построить индекс кодовой базы",
        details="Индексирует выбранную git-ветку в векторное хранилище и граф кода.",
        effects=(Effect.WRITE, Effect.NETWORK),
        scenarios=("Первичная настройка", "Обновление base-индекса"),
        keywords=("rag", "graph", "branch"),
    ),
    ("init",): CommandPresentation(
        summary="Начать настройку",
        details=(
            "Настраивает global .env и per-repo branch config с preview до записи. "
            "Для хранилищ и досок задач включите --advanced."
        ),
        effects=(Effect.WRITE, Effect.NETWORK),
        scenarios=("Первичная настройка", "Добавление репозитория", "Смена credentials"),
        keywords=("config", "env", "repository", "wizard"),
    ),
    ("install",): CommandPresentation(
        summary="Подключить reviewer к AI-клиенту",
        details="Устанавливает MCP-конфигурацию и доступные plugin skills выбранного клиента.",
        effects=(Effect.WRITE, Effect.NETWORK),
        scenarios=("Подключение Codex/Claude/IDE",),
        keywords=("mcp", "plugin", "client"),
    ),
    ("install-skills",): CommandPresentation(
        summary="Установить только skills",
        details="Обновляет skills или plugin выбранного клиента, не меняя reviewer engine.",
        effects=(Effect.WRITE, Effect.NETWORK),
        scenarios=("Обновление workflow skills",),
        keywords=("skills", "plugin", "codex"),
    ),
    ("measure-briefs",): CommandPresentation(
        summary="Пересчитать качество брифов",
        details=(
            "Считает core-recall/precision брифов по PR-мержам git-истории клона "
            "и пишет строки brief_quality; Voyage не тратит."
        ),
        effects=(Effect.READ, Effect.WRITE),
        scenarios=("Бэкофилл корпуса брифов", "Пересчёт после смены core_paths"),
        keywords=("brief", "recall", "backfill", "metrics"),
    ),
    ("measure-client-usage",): CommandPresentation(
        summary="Посчитать токены клиента",
        details="Суммирует четыре бакета из JSONL Codex, Claude Code или другого клиента.",
        effects=(Effect.READ,),
        scenarios=("Сравнение прогонов", "Экспорт расхода в JSON"),
        keywords=("tokens", "usage", "codex", "metrics"),
    ),
    ("migrate-branches",): CommandPresentation(
        summary="Мигрировать legacy base-index",
        details="Переименовывает legacy ref base в primary branch ref после обновления.",
        effects=(Effect.WRITE,),
        scenarios=("Однократная миграция multi-branch",),
        keywords=("migration", "base", "branch"),
    ),
    ("local-context",): CommandPresentation(
        summary="Найти код в рабочей копии",
        details="Возвращает нумерованные строки из файлов, разрешённых .review.yml, в JSON.",
        effects=(Effect.READ,),
        scenarios=("Поиск при недоступном индексе",),
        keywords=("offline", "lexical", "fallback"),
    ),
    ("search",): CommandPresentation(
        summary="Найти код в base-индексе",
        details="Выполняет гибридный semantic/lexical поиск по выбранной ветке.",
        effects=(Effect.READ, Effect.NETWORK),
        scenarios=("Диагностика retrieval", "Поиск символов"),
        keywords=("query", "rag", "code"),
    ),
    ("serve",): CommandPresentation(
        summary="Запустить панель задач и ревью",
        details="Запускает веб-панель на заданном адресе и порту.",
        effects=(Effect.NETWORK,),
        scenarios=("Просмотр задач", "Просмотр истории ревью"),
        keywords=("web", "history", "dashboard", "tasks"),
    ),
    ("start",): CommandPresentation(
        summary="Запустить локальную инфраструктуру",
        details=(
            "Поднимает ParadeDB и Neo4j из управляемого docker-compose "
            "и ждёт готовности их healthcheck."
        ),
        effects=(Effect.NETWORK, Effect.WRITE),
        scenarios=("Перед индексацией", "После перезагрузки машины"),
        keywords=("docker", "compose", "postgres", "neo4j"),
    ),
    ("status",): CommandPresentation(
        summary="Проверить свежесть индекса",
        details="Показывает SHA, drift, chunks, graph nodes и overlay без Voyage-затрат.",
        effects=(Effect.READ,),
        scenarios=("Перед solve-task", "Диагностика индекса"),
        keywords=("drift", "json", "health"),
    ),
    ("stop",): CommandPresentation(
        summary="Остановить локальную инфраструктуру",
        details=(
            "Останавливает контейнеры reviewer, сохраняя named volumes "
            "и построенный индекс."
        ),
        effects=(Effect.WRITE,),
        scenarios=("Освободить ресурсы машины",),
        keywords=("docker", "compose", "stop"),
    ),
    ("web", "install"): CommandPresentation(
        summary="Установить контейнер веб-панели",
        details="Получает образ версии текущего reviewer и запускает панель на loopback-порту.",
        effects=(Effect.NETWORK, Effect.WRITE),
        scenarios=("Первый запуск панели", "Запуск остановленной панели"),
        keywords=("docker", "web", "панель"),
    ),
    ("web", "status"): CommandPresentation(
        summary="Показать адрес веб-панели",
        details="Проверяет состояние контейнера и его опубликованный порт.",
        effects=(Effect.READ,),
        scenarios=("Узнать порт панели",),
        keywords=("docker", "web", "порт"),
    ),
    ("web", "stop"): CommandPresentation(
        summary="Остановить контейнер веб-панели",
        details="Останавливает панель. Опция --remove удаляет её контейнер.",
        effects=(Effect.WRITE, Effect.DESTRUCTIVE),
        scenarios=("Освободить ресурсы", "Сменить порт панели"),
        keywords=("docker", "web", "stop"),
    ),
    ("update",): CommandPresentation(
        summary="Обновить reviewer и integrations",
        details=(
            "Обновляет persistent uv tool package, обнаруженные AI-client integrations, "
            "скилы и управляемый Compose; не перезаписывает пользовательские изменения Compose."
        ),
        effects=(Effect.READ, Effect.NETWORK, Effect.WRITE),
        scenarios=("Полное обновление rag-reviewer",),
        keywords=("pypi", "version", "upgrade", "skills", "compose"),
        special_action="check_update",
    ),
}


PARAMETER_PRESENTATION = {
    ("brief-provenance", "brief"): ParameterPresentation(
        description="Путь к сохранённому Markdown-брифу.",
    ),
    ("brief-provenance", "path"): ParameterPresentation(
        description="Локальный клон для сверки. По умолчанию текущий каталог.",
    ),
    ("brief-provenance", "indexed_sha"): ParameterPresentation(
        ParamSection.ADVANCED, description="SHA исходного снимка для записи метаданных.",
    ),
    ("brief-provenance", "repo_tag"): ParameterPresentation(
        ParamSection.ADVANCED, description="Идентификатор репозитория для записи, например owner/name.",
    ),
    ("brief-provenance", "branch"): ParameterPresentation(
        ParamSection.ADVANCED, description="Ветка исходного снимка для записи метаданных.",
    ),
    ("check", "board_project_values"): ParameterPresentation(ParamSection.ADVANCED),
    ("check", "env_file"): ParameterPresentation(ParamSection.ADVANCED),
    ("init", "path_opt"): ParameterPresentation(ParamSection.ADVANCED),
    ("init", "repo_opt"): ParameterPresentation(ParamSection.ADVANCED),
    ("init", "yes"): ParameterPresentation(ParamSection.ADVANCED),
    ("init", "scope"): ParameterPresentation(
        description="all — общий .env и репозиторий · global — только .env · repo — только ветки",
    ),
    ("index", "ref"): ParameterPresentation(ParamSection.ADVANCED),
    ("index", "branch_opt"): ParameterPresentation(ParamSection.ADVANCED),
    ("search", "branch_opt"): ParameterPresentation(ParamSection.ADVANCED),
    ("status", "branch_opt"): ParameterPresentation(ParamSection.ADVANCED),
    ("install", "path_opt"): ParameterPresentation(ParamSection.ADVANCED),
    ("install", "pin"): ParameterPresentation(ParamSection.ADVANCED),
    ("install", "no_latest"): ParameterPresentation(ParamSection.ADVANCED),
    ("install", "dry_run"): ParameterPresentation(ParamSection.ADVANCED),
    ("install-skills", "path_opt"): ParameterPresentation(ParamSection.ADVANCED),
    ("install-skills", "dry_run"): ParameterPresentation(ParamSection.ADVANCED),
}
