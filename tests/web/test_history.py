"""Тесты ReviewHistory.

Unit fail-soft мокает `_connect`; integration проверяет запись/чтение
в изолированном профиле:
`docker compose --profile test up -d --wait paradedb-test`.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from reviewer.config.settings import Settings
from reviewer.web.history import ReviewHistory


# ---------------------------------------------------------------------------
# Фикстуры
# ---------------------------------------------------------------------------

def _sample_run() -> dict:
    now = datetime.now(timezone.utc)
    return {
        "repo": "owner/repo",
        "pr_number": 42,
        "base_sha": "abc1234",
        "head_sha": "def5678",
        "model": "anthropic/claude-sonnet-4.5",
        "model_verify": None,
        "dry_run": False,
        "started_at": now,
        "finished_at": now,
        "duration_ms": 1500,
        "status": "ok",
        "files_reviewed": 3,
        "files_skipped": 0,
        "files_failed": 0,
        "findings_analyzed": 5,
        "findings_kept": 3,
        "verify_rejected": 2,
        "comments_inline": 2,
        "comments_summary": 1,
        "usage": {"analyze": {"calls": 3, "input_tokens": 1000, "output_tokens": 200,
                               "cache_read_tokens": 0, "cost": 0.01}},
        "config_sources": {
            "sources": {"paths": "home:repos/owner/repo.yml"},
            "shadowed": {"paths": [".review.yml"]},
            "warnings": [],
        },
        "total_cost": 0.01,
        "error_text": None,
    }


def _sample_findings() -> list[dict]:
    return [
        {
            "file": "reviewer/app.py",
            "line": 10,
            "category": "correctness",
            "severity": "high",
            "confidence": 0.9,
            "is_real": True,
            "published": True,
            "inline": True,
            "fingerprint": "abc123",
            "message": "Потенциальный NullPointerException",
        },
        {
            "file": "reviewer/app.py",
            "line": None,
            "category": "style",
            "severity": "low",
            "confidence": 0.6,
            "is_real": True,
            "published": True,
            "inline": False,
            "fingerprint": "def456",
            "message": "Нарушение стиля кода",
        },
    ]


# ---------------------------------------------------------------------------
# Unit: fail-soft при недоступной БД
# ---------------------------------------------------------------------------

def test_record_run_fail_soft_on_bad_dsn():
    """record_run() возвращает None при ошибке подключения — не бросает исключение."""
    history = ReviewHistory("postgresql://bad:bad@localhost:1/nonexistent")

    with patch.object(history, "_connect", side_effect=OSError("database unavailable")):
        result = history.record_run(_sample_run(), _sample_findings())

    assert result is None


def test_record_run_fail_soft_on_exception():
    """record_run() возвращает None при любом исключении в соединении."""
    history = ReviewHistory("postgresql://reviewer:reviewer@localhost:5433/reviewer")

    with patch("reviewer.web.history.ConnectionPool") as mock_pool:
        mock_pool.side_effect = RuntimeError("тестовая ошибка")
        result = history.record_run(_sample_run(), _sample_findings())

    assert result is None


def test_get_trace_fail_soft_on_bad_dsn():
    """get_trace() возвращает [] при недоступной БД — не бросает исключение."""
    history = ReviewHistory("postgresql://bad:bad@localhost:1/nonexistent")

    with patch.object(history, "_connect", side_effect=OSError("database unavailable")):
        result = history.get_trace(1)

    assert result == []


def test_get_trace_fail_soft_on_exception():
    """get_trace() возвращает [] при любом исключении — fail-soft."""
    history = ReviewHistory("postgresql://reviewer:reviewer@localhost:5433/reviewer")

    with patch("reviewer.web.history.ConnectionPool") as mock_pool:
        mock_pool.side_effect = RuntimeError("тестовая ошибка")
        result = history.get_trace(1)

    assert result == []


def test_record_run_defaults_missing_outcome_keys():
    """record_run не падает на находках без outcome/reject_reason (back-compat)."""
    history = ReviewHistory("postgresql://bad:bad@localhost:1/nonexistent")
    captured = {}

    class _Cur:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def executemany(self, sql, rows): captured["rows"] = rows

    class _Conn:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, sql, row=None):
            captured["run_sql"] = sql
            captured["run_row"] = row
            class _R:
                def fetchone(self_inner): return (1,)
            return _R()
        def cursor(self): return _Cur()
        def commit(self): pass

    with patch.object(history, "_connect", return_value=_Conn()):
        rid = history.record_run(_sample_run(), _sample_findings())
    assert rid == 1
    # _sample_findings() без outcome → в строках дефолт None по обоим ключам.
    assert all(r["outcome"] is None and r["reject_reason"] is None
               for r in captured["rows"])
    assert "usage, config_sources, total_cost" in captured["run_sql"]
    assert "%(usage)s, %(config_sources)s, %(total_cost)s" in captured["run_sql"]
    assert json.loads(captured["run_row"]["config_sources"]) == _sample_run()["config_sources"]


@pytest.mark.parametrize("missing", [True, False], ids=["missing", "none"])
def test_record_run_defaults_missing_or_none_config_sources(missing: bool) -> None:
    """Старые и частично заполненные вызовы пишут provenance как пустой объект."""
    history = ReviewHistory("postgresql://bad:bad@localhost:1/nonexistent")
    captured = {}

    class _Conn:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, sql, row=None):
            captured["run_row"] = row

            class _Result:
                def fetchone(self_inner): return (1,)

            return _Result()
        def commit(self): pass

    run = _sample_run()
    if missing:
        run.pop("config_sources")
    else:
        run["config_sources"] = None

    with patch.object(history, "_connect", return_value=_Conn()):
        assert history.record_run(run, []) == 1

    assert json.loads(captured["run_row"]["config_sources"]) == {}


class _Column:
    def __init__(self, name: str) -> None:
        self.name = name


class _ReadCursor:
    def __init__(self, responses: list[tuple[list[str], list[tuple]]], sql: list[str]) -> None:
        self._responses = iter(responses)
        self._sql = sql
        self._rows: list[tuple] = []
        self.description: list[_Column] = []

    def __enter__(self): return self
    def __exit__(self, *args): return False

    def execute(self, sql: str, params: dict) -> None:
        self._sql.append(sql)
        columns, self._rows = next(self._responses)
        self.description = [_Column(name) for name in columns]

    def fetchall(self) -> list[tuple]:
        return self._rows

    def fetchone(self) -> tuple | None:
        return self._rows[0] if self._rows else None


class _ReadConnection:
    def __init__(self, cursor: _ReadCursor) -> None:
        self._cursor = cursor

    def __enter__(self): return self
    def __exit__(self, *args): return False
    def cursor(self) -> _ReadCursor: return self._cursor


def test_list_runs_maps_legacy_null_config_sources_to_empty_object() -> None:
    """Старые строки с SQL NULL получают публичный совместимый пустой provenance."""
    history = ReviewHistory("postgresql://bad:bad@localhost:1/nonexistent")
    sql: list[str] = []
    cursor = _ReadCursor([(["id", "config_sources"], [(1, None)])], sql)

    with patch.object(history, "_connect", return_value=_ReadConnection(cursor)):
        assert history.list_runs() == [{"id": 1, "config_sources": {}}]

    assert "COALESCE(config_sources, '{}'::jsonb) AS config_sources" in sql[0]


def test_get_run_maps_legacy_null_config_sources_to_empty_object() -> None:
    """Деталь прогона также нормализует provenance старой SQL-строки."""
    history = ReviewHistory("postgresql://bad:bad@localhost:1/nonexistent")
    sql: list[str] = []
    cursor = _ReadCursor(
        [(["id", "config_sources"], [(1, None)]), (["id"], [])], sql,
    )

    with patch.object(history, "_connect", return_value=_ReadConnection(cursor)):
        assert history.get_run(1) == {"id": 1, "config_sources": {}, "findings": []}

    assert "COALESCE(config_sources, '{}'::jsonb) AS config_sources" in sql[0]


@pytest.mark.integration
def test_record_and_get_run_persists_outcome():
    """outcome/reject_reason пишутся и читаются обратно."""
    from reviewer.config.settings import Settings
    history = ReviewHistory(Settings().pg_dsn)
    history.init_schema()

    findings = [
        {**_sample_findings()[0], "outcome": "published_inline", "reject_reason": None},
        {"file": "reviewer/x.py", "line": 3, "category": "correctness",
         "severity": "high", "confidence": 0.9, "is_real": False,
         "published": False, "inline": False, "fingerprint": "rej1",
         "message": "false positive", "outcome": "verify_rejected",
         "reject_reason": "line does not exist"},
    ]
    run_id = history.record_run(_sample_run(), findings)
    result = history.get_run(run_id)
    assert result["config_sources"]["sources"]["paths"] == "home:repos/owner/repo.yml"
    by_outcome = {f["outcome"]: f for f in result["findings"]}
    assert by_outcome["published_inline"]["reject_reason"] is None
    assert by_outcome["verify_rejected"]["reject_reason"] == "line does not exist"


@pytest.mark.integration
def test_record_run_self_migrates_missing_columns():
    """record_run сам применяет миграцию схемы на первом вызове (не зависит от serve).

    Симулируем деплой, где review_findings существует со СТАРОЙ схемой (без
    outcome/reject_reason). Свежий ReviewHistory (без явного init_schema — как на
    MCP-пути publish_review) должен домигрировать и записать прогон, а не
    свалиться в fail-soft.
    """
    import psycopg

    from reviewer.config.settings import Settings
    dsn = Settings().pg_dsn

    # 1) гарантируем таблицу, затем откатываем к старой схеме (без новых колонок).
    ReviewHistory(dsn).init_schema()
    with psycopg.connect(dsn) as conn:
        conn.execute("ALTER TABLE review_findings DROP COLUMN IF EXISTS outcome")
        conn.execute("ALTER TABLE review_findings DROP COLUMN IF EXISTS reject_reason")
        conn.commit()

    try:
        # 2) свежий инстанс: _schema_ready=False, init_schema вручную НЕ вызван.
        history = ReviewHistory(dsn)
        findings = [
            {**_sample_findings()[0], "outcome": "published_inline", "reject_reason": None}
        ]
        run_id = history.record_run(_sample_run(), findings)

        # 3) запись прошла (не fail-soft None) и исход читается → миграция применилась сама.
        assert run_id is not None
        result = history.get_run(run_id)
        assert result["findings"][0]["outcome"] == "published_inline"
    finally:
        # Восстанавливаем схему независимо от исхода, чтобы падение теста не
        # каскадировало на последующие integration-тесты (не полагаемся на self-heal).
        ReviewHistory(dsn).init_schema()


@pytest.mark.integration
def test_record_run_self_migrates_missing_config_sources_column():
    """Новый history writer домигрирует provenance-колонку старой review_runs."""
    import psycopg

    dsn = Settings().pg_dsn
    ReviewHistory(dsn).init_schema()
    with psycopg.connect(dsn) as conn:
        conn.execute("ALTER TABLE review_runs DROP COLUMN IF EXISTS config_sources")
        conn.commit()

    try:
        history = ReviewHistory(dsn)
        run_id = history.record_run(_sample_run(), [])

        assert run_id is not None
        assert history.get_run(run_id)["config_sources"] == _sample_run()["config_sources"]
    finally:
        ReviewHistory(dsn).init_schema()


@pytest.mark.integration
def test_schema_idempotent_and_backfill():
    """Повторный init_schema безопасен; бэкфилл проставляет исход старым published."""
    from reviewer.config.settings import Settings
    history = ReviewHistory(Settings().pg_dsn)
    history.init_schema()
    history.init_schema()   # второй раз не падает (ADD COLUMN IF NOT EXISTS)

    # Строка без outcome (эмулируем legacy): published+inline → бэкфилл published_inline.
    findings = [{**_sample_findings()[0]}]   # без ключа outcome → NULL при вставке
    run_id = history.record_run(_sample_run(), findings)
    # Бэкфилл проставляет исход опубликованным строкам при следующем init_schema.
    history.init_schema()
    result = history.get_run(run_id)
    assert result["findings"][0]["outcome"] == "published_inline"


# ---------------------------------------------------------------------------
# Integration: запись и чтение прогона
# ---------------------------------------------------------------------------

@pytest.mark.integration
def test_record_and_get_run():
    """Записать прогон с находками и прочитать его обратно."""
    from reviewer.config.settings import Settings
    pg_dsn = Settings().pg_dsn

    history = ReviewHistory(pg_dsn)
    history.init_schema()

    run = _sample_run()
    findings = _sample_findings()
    run_id = history.record_run(run, findings)
    assert run_id is not None
    assert isinstance(run_id, int)

    result = history.get_run(run_id)
    assert result is not None
    assert result["repo"] == "owner/repo"
    assert result["pr_number"] == 42
    assert result["status"] == "ok"
    assert result["files_reviewed"] == 3
    assert result["findings_kept"] == 3
    assert len(result["findings"]) == 2

    f0 = result["findings"][0]
    assert f0["file"] == "reviewer/app.py"
    assert f0["category"] == "correctness"
    assert f0["severity"] == "high"
    assert f0["inline"] is True


@pytest.mark.integration
def test_get_run_returns_none_for_unknown_id():
    """get_run() возвращает None для несуществующего id."""
    from reviewer.config.settings import Settings
    pg_dsn = Settings().pg_dsn

    history = ReviewHistory(pg_dsn)
    history.init_schema()

    result = history.get_run(999_999_999)
    assert result is None


@pytest.mark.integration
def test_list_runs_filters():
    """list_runs() фильтрует по repo и status."""
    from reviewer.config.settings import Settings
    pg_dsn = Settings().pg_dsn

    history = ReviewHistory(pg_dsn)
    history.init_schema()

    run1 = {**_sample_run(), "repo": "owner/repo-a", "status": "ok"}
    run2 = {**_sample_run(), "repo": "owner/repo-b", "status": "error"}
    history.record_run(run1, [])
    history.record_run(run2, [])

    by_repo = history.list_runs(repo="owner/repo-a")
    assert all(r["repo"] == "owner/repo-a" for r in by_repo)

    by_status = history.list_runs(status="error")
    assert all(r["status"] == "error" for r in by_status)


@pytest.mark.integration
def test_stats_returns_expected_shape():
    """stats() возвращает словарь с нужными ключами."""
    from reviewer.config.settings import Settings
    pg_dsn = Settings().pg_dsn

    history = ReviewHistory(pg_dsn)
    history.init_schema()
    history.record_run(_sample_run(), _sample_findings())

    data = history.stats(days=30)
    assert "total_runs" in data
    assert "total_cost" in data
    assert "avg_cost_per_run" in data
    assert "total_findings" in data
    assert "verify_reject_rate" in data
    assert "cost_over_time" in data
    assert "runs_over_time" in data
    assert "findings_by_category" in data
    assert "findings_by_severity" in data

    assert data["total_runs"] >= 1
    assert isinstance(data["cost_over_time"], list)
    assert isinstance(data["findings_by_category"], list)


# ---------------------------------------------------------------------------
# Integration: запись и чтение трейса (review_steps)
# ---------------------------------------------------------------------------

def _sample_steps() -> list[dict]:
    """Список шагов трейса в формате TraceLog.snapshot()."""
    return [
        {
            "seq": 1,
            "stage": "analyze",
            "unit": "reviewer/app.py",
            "kind": "prompt",
            "name": None,
            "text": "Текст промпта",
            "tool_calls": None,
            "tokens": 0,
            "cost": 0.0,
        },
        {
            "seq": 2,
            "stage": "analyze",
            "unit": "reviewer/app.py",
            "kind": "llm_call",
            "name": None,
            "text": "Рассуждение модели",
            "tool_calls": [{"name": "search_code", "args": {"query": "def connect"}}],
            "tokens": 250,
            "cost": 0.005,
        },
        {
            "seq": 3,
            "stage": "analyze",
            "unit": "reviewer/app.py",
            "kind": "tool_call",
            "name": "search_code",
            "text": "Результат поиска",
            "tool_calls": [{"name": "search_code", "args": {"query": "def connect"}}],
            "tokens": 0,
            "cost": 0.0,
        },
    ]


@pytest.mark.integration
def test_record_run_with_steps_and_get_trace():
    """Записать прогон с шагами трейса и прочитать их через get_trace()."""
    from reviewer.config.settings import Settings
    pg_dsn = Settings().pg_dsn

    history = ReviewHistory(pg_dsn)
    history.init_schema()

    run_id = history.record_run(_sample_run(), _sample_findings(), steps=_sample_steps())
    assert run_id is not None

    trace = history.get_trace(run_id)
    assert isinstance(trace, list)
    assert len(trace) == 3

    # Шаги должны быть упорядочены по seq
    seqs = [s["seq"] for s in trace]
    assert seqs == sorted(seqs)

    # Проверяем поля первого шага
    s0 = trace[0]
    assert s0["stage"] == "analyze"
    assert s0["unit"] == "reviewer/app.py"
    assert s0["kind"] == "prompt"
    assert s0["text"] == "Текст промпта"
    assert s0["tokens"] == 0

    # Проверяем шаг с llm_call — tool_calls должен вернуться как список
    s1 = trace[1]
    assert s1["kind"] == "llm_call"
    assert s1["tool_calls"] is not None
    assert isinstance(s1["tool_calls"], list)
    assert s1["tool_calls"][0]["name"] == "search_code"


@pytest.mark.integration
def test_get_trace_empty_for_run_without_steps():
    """get_trace() возвращает [] для прогона без шагов."""
    from reviewer.config.settings import Settings
    pg_dsn = Settings().pg_dsn

    history = ReviewHistory(pg_dsn)
    history.init_schema()

    run_id = history.record_run(_sample_run(), [], steps=None)
    assert run_id is not None

    trace = history.get_trace(run_id)
    assert trace == []


@pytest.mark.integration
def test_get_trace_unknown_run_id():
    """get_trace() возвращает [] для несуществующего run_id."""
    from reviewer.config.settings import Settings
    pg_dsn = Settings().pg_dsn

    history = ReviewHistory(pg_dsn)
    history.init_schema()

    trace = history.get_trace(999_999_998)
    assert trace == []


@pytest.mark.integration
def test_days_since_last_run():
    pg_dsn = Settings().pg_dsn
    history = ReviewHistory(pg_dsn)
    history.init_schema()
    run = _sample_run()
    history.record_run(run, _sample_findings())
    assert history.days_since_last_run(run["repo"]) == 0
    assert history.days_since_last_run("nonexistent/repo") is None


# ---------------------------------------------------------------------------
# PRI-249: качество брифа solve-task
# ---------------------------------------------------------------------------


def test_record_brief_quality_fail_soft_without_db():
    """Недоступная БД не роняет запись метрики — возвращается None.

    Соединение мокается (как в остальных fail-soft тестах файла), а не
    подставляется реальный битый DSN: unit-гвард сессии (``tests/conftest.py``)
    блокирует создание ``ConnectionPool`` в любом unit-тесте, поэтому
    имитируем именно сбой соединения, а не обходим гвард.
    """
    from reviewer.services.brief_quality import BriefQualityMeasurement
    from reviewer.web.history import ReviewHistory

    history = ReviewHistory("postgresql://nobody@127.0.0.1:1/none")
    with patch.object(history, "_connect", side_effect=OSError("database unavailable")):
        assert history.record_brief_quality(
            1, "owner/repo", 42, "deadbeef",
            BriefQualityMeasurement(status="measured", task_key="PRI-999"),
        ) is None


def test_record_brief_quality_sql_is_idempotent_and_nullable(monkeypatch):
    """Запись обязана быть UPSERT'ом по идентичности строки, а run_id — необязательным.

    Проверяется фактический SQL, отданный драйверу: без ON CONFLICT повторный
    finish_task создаст вторую строку, а без COALESCE уникальность не покроет
    строки с task_key IS NULL (в SQL NULL ≠ NULL).
    """
    captured = {}

    class _Cur:
        def fetchone(self):
            return (1,)

    class _Conn:
        def execute(self, sql, params):
            captured["sql"] = sql
            captured["params"] = params
            return _Cur()

        def commit(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    history = ReviewHistory("postgresql://unused")
    monkeypatch.setattr(history, "_connect", lambda: _Conn())
    measurement = SimpleNamespace(
        task_key="PRI-1", status="measured", brief_path="b.md", expected=1,
        expected_core=1, predicted=1, hit_core=1, core_recall=1.0, raw_recall=1.0,
        precision=1.0, misses={}, predicted_paths=(), expected_core_paths=(),
        hit_core_paths=(),
    )
    assert history.record_brief_quality(None, "o/r", 7, "sha", measurement) == 1
    assert "ON CONFLICT" in captured["sql"]
    assert "COALESCE(task_key, '')" in captured["sql"]
    assert "COALESCE(EXCLUDED.run_id, brief_quality.run_id)" in captured["sql"]
    assert captured["params"]["run_id"] is None


def test_brief_quality_read_failure_is_not_an_empty_report():
    history = ReviewHistory("postgresql://nobody@127.0.0.1:1/none")
    with patch.object(history, "_connect", side_effect=OSError("database unavailable")):
        with pytest.raises(OSError):
            history.brief_quality_trend(days=None)


def test_brief_quality_trend_unions_paths_not_averages_recall():
    """Критерий 4 PRI-259 на чтении: task-level recall — union множеств путей, не среднее.

    `test_brief_quality_roundtrip_and_task_union` ниже проверяет то же самое,
    но помечен `@pytest.mark.integration` и не входит в обычный `pytest -q` —
    единственный тест на этот путь чтения не выполняется юнит-прогоном. Этот
    тест мокает `_connect` (as в остальных unit-тестах файла) и проверяет тот
    же путь `brief_quality_trend`/`by_task` без БД: две строки одной задачи с
    непересекающимся ядром и попаданиями дают `core_recall`, который различает
    объединение множеств и усреднение построчных `core_recall`. Построчно
    recall — 0.5 (1 из {a, b}) и 1.0 (2 из {b, c}); их среднее — 0.75. Union
    даёт ядро {a, b, c} и попадания {a, b, c} — recall 1.0. Совпадение с 0.75
    означало бы регресс на построчное усреднение — оно молча делает онлайн-
    число несопоставимым с точкой «до» (`bulk_core_recall_median ≈ 0.373`,
    `bulk_n_measured = 4`), посчитанной офлайн через union по задаче.
    """
    from datetime import datetime, timezone

    history = ReviewHistory("postgresql://bad:bad@localhost:1/nonexistent")
    now = datetime.now(timezone.utc)

    class _Result:
        def __init__(self, rows):
            self._rows = rows

        def fetchall(self):
            return self._rows

    class _Conn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            rows = [
                ("owner/repo", now, "PRI-999", 1, "measured", ["a"], ["a", "b"], ["a"], None),
                ("owner/repo", now, "PRI-999", 2, "measured", ["b", "c"], ["b", "c"], ["b", "c"], None),
            ]
            return _Result(rows)

    with patch.object(history, "_connect", return_value=_Conn()):
        data = history.brief_quality_trend(days=30)

    assert len(data["trend"]) == 1
    point = data["trend"][0]
    assert point["expected_core"] == 3          # union {a, b} ∪ {b, c} = {a, b, c}
    assert point["hit_core"] == 3               # union {a} ∪ {b, c} = {a, b, c}
    assert point["core_recall"] == pytest.approx(1.0)
    assert point["core_recall"] != pytest.approx(0.75), (
        "0.75 — построчное усреднение (0.5, 1.0); допущено регрессом union → average"
    )


@pytest.mark.integration
def test_brief_quality_roundtrip_and_task_union():
    """Два PR одной задачи объединяются в одну точку — как в офлайн-харнессе.

    repo уникален на прогон: таблица истории живёт между запусками, и фильтр по
    репозиторию — единственный способ изолировать выборку теста от чужих строк.
    """
    import uuid

    from reviewer.metrics.brief_quality.recall import BULK_CORE_THRESHOLD
    from reviewer.services.brief_quality import BriefQualityMeasurement

    repo = f"pri249/union-{uuid.uuid4().hex[:8]}"
    history = ReviewHistory(Settings().pg_dsn)
    history.init_schema()
    run_a = history.record_run({**_sample_run(), "pr_number": 900001}, [])
    run_b = history.record_run({**_sample_run(), "pr_number": 900002}, [])

    history.record_brief_quality(
        run_a, repo, 1, "sha1",
        BriefQualityMeasurement(
            status="measured", task_key="PRI-999", brief_path="docs/superpowers/briefs/b.md",
            expected=2, expected_core=2, predicted=2, hit_core=1,
            core_recall=0.5, raw_recall=0.5, precision=0.5,
            misses={"tests/": 1},
            predicted_paths=("reviewer/a.py", "reviewer/b.py"),
            expected_core_paths=("reviewer/a.py", "reviewer/c.py"),
            hit_core_paths=("reviewer/a.py",),
        ),
    )
    history.record_brief_quality(
        run_b, repo, 2, "sha2",
        BriefQualityMeasurement(
            status="measured", task_key="PRI-999", brief_path="docs/superpowers/briefs/b.md",
            expected=1, expected_core=1, predicted=2, hit_core=1,
            core_recall=1.0, raw_recall=1.0, precision=0.5,
            misses={"docs/": 2},
            predicted_paths=("reviewer/a.py", "reviewer/b.py"),
            expected_core_paths=("reviewer/b.py",),
            hit_core_paths=("reviewer/b.py",),
        ),
    )

    data = history.brief_quality_trend(days=30, repo=repo)
    assert len(data["trend"]) == 1                      # обе строки — одна задача
    point = data["trend"][0]
    assert point["task_key"] == "PRI-999"
    assert point["expected_core"] == 3                  # union {a, c} ∪ {b}
    assert point["hit_core"] == 2                       # union {a} ∪ {b}
    assert point["core_recall"] == pytest.approx(2 / 3)
    assert data["aggregate"]["n_measured"] == 1
    assert data["bulk_threshold"] == BULK_CORE_THRESHOLD
    assert {m["category"]: m["count"] for m in data["misses"]} == {"tests/": 1, "docs/": 2}


@pytest.mark.integration
def test_brief_quality_no_measurement_is_separate():
    """status != measured считается отдельно и не мешается в медиану."""
    import uuid

    from reviewer.services.brief_quality import BriefQualityMeasurement

    repo = f"pri249/nomeasure-{uuid.uuid4().hex[:8]}"
    history = ReviewHistory(Settings().pg_dsn)
    history.init_schema()
    run = history.record_run({**_sample_run(), "pr_number": 900003}, [])
    history.record_brief_quality(
        run, repo, 3, "sha3",
        BriefQualityMeasurement(status="no_brief", task_key="PRI-777"),
    )
    data = history.brief_quality_trend(days=30, repo=repo)
    assert data["trend"] == []
    assert data["aggregate"]["n_measured"] == 0
    assert data["no_measurement_by_status"] == {"no_brief": 1}


@pytest.mark.integration
def test_record_brief_quality_second_write_updates_row_and_keeps_run_id():
    """Повтор съёма не плодит строку, а run_id дописывается позже (крит. 2 и 5 PRI-270).

    repo уникален на прогон — как и в остальных integration-тестах файла,
    единственный способ изолировать выборку от чужих строк истории.

    Третий шаг (real₁ → real₂) — не то же самое, что None → real: он ловит
    именно реверс аргументов `COALESCE(EXCLUDED.run_id, brief_quality.run_id)`.
    С реверсом строка застряла бы на первом run_id навсегда, а сценарий
    None → real этого не отличил бы от корректного поведения — EXCLUDED.run_id
    там NULL в обоих случаях, и COALESCE отдал бы старое значение независимо
    от порядка аргументов.
    """
    import uuid

    from reviewer.services.brief_quality import BriefQualityMeasurement

    repo = f"pri270/idem-{uuid.uuid4().hex[:8]}"
    history = ReviewHistory(Settings().pg_dsn)
    history.init_schema()
    measurement = BriefQualityMeasurement(status="measured", task_key="PRI-1", core_recall=0.5)

    history.record_brief_quality(None, repo, 7, "sha1", measurement)
    history.record_brief_quality(None, repo, 7, "sha1", measurement)

    with history._connect() as conn:
        rows = conn.execute(
            "SELECT run_id FROM brief_quality WHERE repo = %s AND pr_number = %s",
            (repo, 7),
        ).fetchall()
    assert len(rows) == 1
    assert rows[0][0] is None

    run_id = history.record_run({**_sample_run(), "pr_number": 900004}, [])
    history.record_brief_quality(run_id, repo, 7, "sha2", measurement)

    with history._connect() as conn:
        rows = conn.execute(
            "SELECT run_id FROM brief_quality WHERE repo = %s AND pr_number = %s",
            (repo, 7),
        ).fetchall()
    assert len(rows) == 1
    assert rows[0][0] == run_id

    run_id_2 = history.record_run({**_sample_run(), "pr_number": 900005}, [])
    history.record_brief_quality(run_id_2, repo, 7, "sha3", measurement)

    with history._connect() as conn:
        rows = conn.execute(
            "SELECT run_id FROM brief_quality WHERE repo = %s AND pr_number = %s",
            (repo, 7),
        ).fetchall()
    assert len(rows) == 1
    assert rows[0][0] == run_id_2
    assert run_id_2 != run_id


# ---------------------------------------------------------------------------
# Разрез трейса по стадиям (PRI-247, задача 5)
# ---------------------------------------------------------------------------

def test_stage_breakdown_groups_steps_and_bytes():
    steps = [
        {"stage": "analyze", "tool_calls": [{"args_bytes": 10, "result_bytes": 100}]},
        {"stage": "analyze", "tool_calls": [{"args_bytes": 5, "result_bytes": 50}]},
        {"stage": "verify", "tool_calls": [{"args_bytes": 1, "result_bytes": 2}]},
        {"stage": "client", "tool_calls": None},
    ]
    from reviewer.web.history import aggregate_stages
    rows = aggregate_stages(steps)
    by_stage = {r["stage"]: r for r in rows}
    assert by_stage["analyze"] == {
        "stage": "analyze", "steps": 2, "args_bytes": 15, "result_bytes": 150}
    assert by_stage["verify"]["steps"] == 1
    assert by_stage["client"] == {
        "stage": "client", "steps": 1, "args_bytes": 0, "result_bytes": 0}


def test_stage_breakdown_of_empty_trace_is_empty():
    from reviewer.web.history import aggregate_stages
    assert aggregate_stages([]) == []


def test_merge_stage_costs_without_usage_leaves_cost_none():
    """Прогон без usage.by_stage (старый прогон / упавший хук) — cost всюду None."""
    from reviewer.web.history import aggregate_stages, merge_stage_costs

    steps = [{"stage": "analyze", "tool_calls": [{"args_bytes": 10, "result_bytes": 20}]}]
    rows = aggregate_stages(steps)

    merged = merge_stage_costs(rows, None)
    assert merged == [
        {"stage": "analyze", "steps": 1, "args_bytes": 10, "result_bytes": 20, "cost": None}
    ]

    merged_empty_dict = merge_stage_costs(rows, {})
    assert merged_empty_dict[0]["cost"] is None


def test_merge_stage_costs_with_usage_weighs_and_unions_stages():
    """Прогон с usage.by_stage: расход взвешивается, множества стадий объединяются."""
    from reviewer.web.history import aggregate_stages, merge_stage_costs

    steps = [
        {"stage": "analyze", "tool_calls": [{"args_bytes": 10, "result_bytes": 20}]},
        {"stage": "client", "tool_calls": None},
    ]
    rows = aggregate_stages(steps)
    usage_by_stage = {
        # Совпадает со стадией трейса — расход должен взвеситься.
        "analyze": {"fresh_in": 100, "output": 100, "cache_write": 100, "cache_read": 100},
        # Есть только у хука (не у серверного трейса) — должна появиться отдельной строкой.
        "orchestrator": {"fresh_in": 50, "output": 0, "cache_write": 0, "cache_read": 0},
    }

    merged = merge_stage_costs(rows, usage_by_stage)
    by_stage = {r["stage"]: r for r in merged}

    # 100×1 + 100×5 + 100×1.25 + 100×0.1 = 735 — веса из брифа приёмки (критерий 6).
    assert by_stage["analyze"]["cost"] == pytest.approx(735.0)
    assert by_stage["analyze"]["steps"] == 1

    # "client" есть только в трейсе — cost неизвестен, а не 0.
    assert by_stage["client"]["cost"] is None

    # "orchestrator" есть только в usage.by_stage — появляется с нулевыми steps/bytes.
    assert by_stage["orchestrator"] == {
        "stage": "orchestrator", "steps": 0, "args_bytes": 0, "result_bytes": 0, "cost": 50.0,
    }

def test_quality_partitions_repositories_and_reads_legacy_json():
    from unittest.mock import MagicMock

    history = ReviewHistory("mock")
    conn = MagicMock()
    now = datetime.now(timezone.utc)
    conn.execute.return_value.fetchall.return_value = [
        ("o/a", now, "TASK-2", 12, "measured", '["a"]', '["a"]', '["a"]', '{"test":1}'),
        ("o/b", now, "TASK-2", 12, "measured", ["b"], ["c"], [], {}),
        ("o/a", now, "TASK-1", 1, "measured", "bad JSON", [], None, []),
        ("o/b", now, None, 2, "no_brief", [], [], [], {"test": "3", "bad": {}}),
    ]
    with patch.object(history, "_connect") as connect:
        connect.return_value.__enter__.return_value = conn
        result = history.brief_quality_trend(days=None)
    assert result["measurement_rows"] == 4
    assert {p["repo"]: p["core_recall"] for p in result["trend"]} == {"o/a": 1.0, "o/b": 0.0}
    assert result["aggregate"]["core_recall_median"] == 0.5
    assert result["no_measurement_by_status"] == {"historical_paths_unavailable": 1, "no_brief": 1}
    assert result["misses"] == [{"category": "test", "count": 4}]
    assert conn.execute.call_args.args[1] == {"days": None, "repo": None}
