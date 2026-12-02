"""Guardrail: solve-task фиксирует спеку brief + адаптивный relevance-фильтр (PRI-146, PRI-202).

Шаг 4 SKILL.md должен нести: скелет-шаблон brief, адаптивный (без фиксированных
числовых колпаков для Related work/Relevant code/Test exemplars — ретрив уже
ограничен server-side cliff/rails, PRI-202) relevance-фильтр, dropped-count и
бинарное правило релевантности. Тест не пинит точные формулировки — только
стабильные маркеры спеки, чтобы правка не удалила её молча.
"""
import re
from pathlib import Path

from .test_assembled_prompts import assemble

ROOT = Path(__file__).resolve().parents[2]


def _solve() -> str:
    return assemble("solve-task/SKILL.md")


STEP5_RE = re.compile(
    r"^5\. \*\*Hand off to development\.\*\*(.*?)^## Failure handling", re.DOTALL | re.MULTILINE
)


def test_solve_task_brief_spec_present():
    text = _solve()
    assert "# Brief —" in text                 # скелет-шаблон brief
    assert "No fixed ceilings" in text          # адаптивный колпак (PRI-202, не «≤N»)
    assert "bounded server-side" in text        # ретрив уже ограничен cliff/rails
    assert "(dropped" in text                   # конвенция dropped-count
    assert "directly informs" in text           # бинарное правило релевантности


def test_solve_task_passes_project_scope():
    text = _solve()
    assert "project=" in text
    assert "task_board.project" in text


def test_solve_task_persists_brief():
    """PRI-163: шаг персиста брифа в docs/superpowers/briefs/ + ссылка на путь в хендоффе."""
    text = _solve()
    assert "docs/superpowers/briefs/" in text   # целевой путь персиста
    assert "Persist the brief" in text          # шаг персиста присутствует
    assert "file path" in text                  # хендофф ссылается на путь к файлу
    assert "Board-less" in text                 # сохранение и без ключа (slug)


def test_solve_task_dedupes_related_sources():
    """PRI-164(b): «Related work» дедупится по ключу между linked и similar."""
    text = _solve()
    assert "Dedup related sources by key" in text   # явный шаг дедупа
    assert "linked ∪ similar" in text               # оба источника, слитые
    assert "canonical task key" in text             # дедуп по каноническому ключу


def test_solve_task_handles_thin_criteria_without_provider_playbook():
    """Тонкие критерии fail-open остаются пустыми, не включая provider-specific чтение."""
    text = _solve()
    section = re.search(r"\*\*Thin criteria.*?(?=\n\s*- \*\*Miss\*\*)", text, re.DOTALL)
    assert section
    assert "(?i)(критери|приёмк|acceptance)" in section.group()
    assert "leave `criteria` empty" in section.group()
    assert "Do NOT call `index_task`" in section.group()
    assert "task-context-" not in section.group()


def test_solve_task_includes_test_exemplars():
    """PRI-162: solve-task подмешивает тест-образцы (include_tests) для TDD-хендоффа."""
    text = _solve()
    assert "include_tests=True" in text     # тест-ретрив в шаге 3
    assert "Test exemplars" in text         # секция скелета брифа


def test_solve_task_uses_structured_reference_workflow():
    text = _solve()
    step4 = text.split("4. **Distill the solution brief.**", 1)[1]
    verification = " ".join(step4.split("**Persist the brief", 1)[0].split())
    for token in (
        "`references`", "`section`", "`path`", "`line`", "`reason`", "`role`",
        "`edit`", "`read`", "`code`", "`test_exemplars`", "`render_status`",
        "`ok`", "`empty`", "`invalid_format`", "`evidence_unavailable`",
    ):
        assert token in verification
    assert re.search(r"`verify_task_brief\(evidence_id=.*?, references=", verification)
    assert re.search(r"copy (?:the )?`markdown`.*?without changes", verification, re.IGNORECASE)
    assert "same reviewer MCP connection" in verification
    persistence = " ".join(step4.split("**Persist the brief", 1)[1].split())
    assert "read the saved file back" in persistence
    assert 'matches the verifier\'s `markdown` exactly' in persistence


def test_solve_task_legacy_verifier_checks_citations_when_available():
    text = " ".join(_solve().split())
    fallback = text.split("**Legacy fallback.**", 1)[1].split("**Persist the brief", 1)[0]
    assert re.search(r"`verify_task_brief\(evidence_id=.*?, citations=", fallback)
    assert "only entries with a `verified` verdict" in fallback


def test_solve_task_legacy_fallback_checks_visible_rows():
    text = _solve()
    fallback = re.search(r"\*\*Legacy fallback\.\*\*(.*?)\*\*Persist the brief", text, re.DOTALL)
    assert fallback
    guidance = " ".join(fallback[1].split())
    assert "fully visible numbered rows" in guidance
    assert "row immediately before `[...truncated]`" in guidance
    assert "the marker and all subsequent rows" in guidance
    assert "Do not add `<!-- reviewer:verified-citations -->`" in fallback[1]


def test_solve_task_warns_only_for_dirty_paths_in_final_relevant_code():
    step4 = _solve().split("4. **Distill the solution brief.**", 1)[1]
    before_persistence = step4.split("**Persist the brief (survivability).**", 1)[0]
    _, heading, instructions = before_persistence.partition(
        "**Check local changes in the final Relevant code paths.**"
    )
    assert heading
    step = " ".join(instructions.split())
    assert "only the file paths of the final `## Relevant code` entries" in step
    assert "git --no-optional-locks --literal-pathspecs" in step
    assert "status --porcelain=v1 -z --untracked-files=all --no-renames --" in step
    assert "exact intersection" in step
    assert "When the intersection is non-empty" in step
    assert "`## Constraints / open questions`" in step
    assert "Рабочая копия содержит незакоммиченные изменения" in step
    assert "If Git fails, continue normally" in step
    assert "Preserve the verified citation blocks verbatim" in step


def test_solve_task_lazy_expansion_present():
    """PRI-202: ленивый перевызов search_codebase с большим top_k под cliff/rails-хвост."""
    text = _solve()
    assert "Lazy expansion (no user prompt)" in text  # шаг присутствует, без интеррапта
    assert "top_k=" in text                           # перевызов с большим потолком


def test_solve_task_uses_bounded_local_search_after_code_retrieval_fails():
    text = _solve()
    start = text.index("**Local lexical fallback.**")
    stop = text.index("**Stale summary handling.**", start)
    fallback = " ".join(text[start:stop].split())
    for instruction in (
        "no usable numbered code",
        "Keep usable BM25 excerpts",
        "reviewer local-context --path",
        "before any other local content search, even if the reviewer MCP server is unavailable",
        "Enumerate allowed paths before reading content",
        "in a separate call before searching file contents",
        "paths.ignore",
        "up to three",
        "at most 20",
        "five",
        "fully visible",
        "лексический fallback — без семантики",
        "verbatim",
    ):
        assert instruction in fallback
    verify = text.split("**Verify references before saving.**", 1)[1]
    assert "## Local code" in verify
    assert "outside the verifier" in verify
    assert "skip provenance capture" in text
    step5 = STEP5_RE.search(text)
    assert step5 and "saved local fallback" in step5[1]
    assert "formulation alone" not in text.split("## Failure handling")[-1]


def test_solve_task_warns_on_existing_artifacts():
    """PRI-176: solve-task проверяет существующие briefs/specs/plans и предупреждает, не блокируя."""
    text = _solve()
    assert "*-<KEY>-*.md" in text               # glob без даты
    assert "docs/superpowers/specs/" in text    # проверка спек
    assert "docs/superpowers/plans/" in text    # проверка планов
    assert "case-insensitive" in text            # insensitive matching
    assert "[Y/n]" in text                       # предупреждение с выбором
    assert "[existing_artifacts]" in text        # тег в Constraints
    assert "Do NOT block" in text or "not block" in text  # не блокировка


def test_solve_task_asks_brief_model_choice():
    """PRI-208: тир модели для сборки брифа спрашивается — требование живо, но с PRI-243
    переехало из Step 1.5 в панель стартового опроса (Step 0 `0. **Startup survey.**`)."""
    text = _solve()
    assert "0. **Startup survey.**" in text, "нет стартовой панели опроса (Step 0)"
    assert "**Brief model tier**" in text, (
        "нет вопроса о тире модели для брифа в стартовой панели"
    )
    # Значения тира и рекомендация-дефолт — mid.
    assert "`cheap`" in text and "`mid`" in text and "`premium`" in text, (
        "не все значения тира (cheap/mid/premium) присутствуют"
    )
    assert "`mid` (recommended)" in text, (
        "скилл не рекомендует mid как дефолт-тир"
    )


def test_solve_task_dispatches_brief_subagent_on_chosen_model():
    """Путь A: шаги 2–4 диспатчатся сабагентом на выбранной модели; путь B — inline-фолбэк."""
    text = _solve()
    assert "dispatch a subagent on the chosen model" in text, (
        "нет диспатча сабагента на выбранной модели (путь A)"
    )
    assert "per-subagent model override unavailable" in text, (
        "нет inline-фолбэка для CLI без per-subagent override (путь B)"
    )


def test_solve_task_records_brief_model_marker():
    """Оркестратор дописывает в бриф строку-маркер «Собран на: …»."""
    text = _solve()
    assert "Собран на" in text, (
        "нет строки-маркера «Собран на: <tier/модель>» (наблюдаемость выбора)"
    )


def test_solve_task_hints_implementations_for_oo():
    """OO/registry-хинт: family (inheritance + structural match) и directed implementations."""
    text = _solve()
    assert "implementations" in text          # тул назван в шаге graph-deepening
    assert "family" in text                   # PRI-251: family — предпочтительный тул для rollout-задач
    assert "inheritance" in text or "IMPLEMENTS" in text or "наслед" in text  # смысл directed-обхода


def test_solve_task_uses_only_generic_board_metadata():
    text = _solve().lower()
    for token in ("create_target", "done_target", "options", "targets", "required_for", "choices"):
        assert token in text
    for forbidden in ("yougile", "youtrack", "done_column", "done_state", "status_field", "api_key"):
        assert forbidden not in text


def test_solve_task_step5_asks_for_brief_link_not_verbatim_constraints():
    """PRI-177 (урезанный скоуп): Step 5 требует provenance-ссылку на бриф в спеке
    и явно запрещает копировать Constraints verbatim.

    Ассерты режутся по региону шага 5, а не по всему файлу: `Constraints` и
    `docs/superpowers/briefs/` встречаются в SKILL.md многократно (шаги 0, 4),
    поэтому whole-file-ассерт остался бы зелёным даже при удалённом шаге 5.
    """
    text = _solve()
    m = STEP5_RE.search(text)
    assert m, "Step 5 (hand off) не найден — заголовок шага переименован"
    step5 = m.group(1)
    assert "docs/superpowers/briefs/" in step5   # путь брифа = якорь трассы
    assert "provenance" in step5.lower()         # просим записать происхождение
    assert "Do NOT ask it to copy" in step5      # явный запрет
    assert "verbatim" in step5


def test_solve_task_captures_and_rechecks_saved_brief():
    text = " ".join(_solve().split())
    persisted = text.split("**Persist the brief (survivability).**", 1)[1]
    assert "brief-provenance" in persisted
    assert "`--indexed-sha` from `payload.preflight.indexed_sha`" in persisted
    step5 = re.search(STEP5_RE, _solve())
    assert step5
    assert "brief-provenance" in step5[1]
    assert "before planning" in step5[1]
