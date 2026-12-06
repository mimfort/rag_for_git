import io
import json
from unittest.mock import MagicMock

import pytest

from reviewer.entrypoints.pr_backfill import missing_board_identities, read_pulls
from reviewer.tasks.graph import PRRef, TaskGraph
from reviewer.tasks.pr_evidence import PullEvidence, TaskIdentity, plan_links, task_evidence
from reviewer.tasks.service import TaskService

PR = PRRef("team/repo", 298, "https://github.com/team/repo/pull/298", "a" * 40)


def test_confirmed_metadata_preserves_every_task_but_ignores_incidental_refs():
    body = """Задача: [ID-42](https://board.example/42)
## Изменения
- PRI-100. UI for #1; compare PRI-111
- PRI-101: source window
- PRI-999 is blocked
<!--
- PRI-68. Hidden.
-->
```markdown
- PRI-222. Example
```
> - PRI-333. Quote
## Follow-up
- PRI-444. Another issue
"""
    assert task_evidence("Improve lookup (PRI-100, PRI-101)", body, "codex/pri-101-detail") == {
        "PRI-100": {"pr_title", "pr_body"}, "PRI-101": {"pr_title", "pr_body", "pr_branch"},
        "ID-42": {"pr_body"},
    }
    assert task_evidence("Обновить для релиза APP-5 и APP-6", "", "") == {
        "APP-5": {"pr_title"}, "APP-6": {"pr_title"},
    }
    assert task_evidence("See #298", "#298\nPRI-5 elsewhere", "deps/other-pri-7") == {}
    assert task_evidence("", "", "dependabot/foo/checkout-3") == {}
    assert task_evidence("", "", "gh/pri-10abc") == {}


def test_only_unambiguous_scoped_task_codes_reach_canonical_graph_node():
    tasks = [TaskIdentity("ID-41", ("PRI-1", "PRI-8"), "A"),
             TaskIdentity("ID-42", ("PRI-2", "PRI-8", "ID-41"), "B")]
    codes = {code: {"pr_title"} for code in ("PRI-1", "PRI-2", "PRI-8", "ID-41", "MISSING-1")}
    codes["ID-42"] = {"review_task_key"}
    rows, skipped = plan_links("PRI", [PullEvidence(PR, "two tasks", codes)], tasks)
    assert [(r["key"], r["evidence"]) for r in rows] == [
        ("ID-41", ["pr_title:PRI-1"]), ("ID-42", ["pr_title:PRI-2", "review_task_key:ID-42"]),
    ]
    assert [(r["code"], r["reason"]) for r in skipped] == [
        ("PRI-8", "ambiguous"), ("ID-41", "ambiguous"), ("MISSING-1", "unknown"),
    ]
    assert all(r["project"] == "PRI" and r["sha"] == PR.sha for r in rows)


def test_unscoped_explicit_review_key_requires_unique_owner_and_discards_other_guesses():
    graph, store = MagicMock(), MagicMock()
    service = TaskService(store, graph, None)
    pull = PullEvidence(PR, "PRI-2", {"PRI-2": {"pr_title"}, "PRI-1": {"review_task_key"}})
    store.unique_pr_task_identity.return_value = None
    service.link_review_tasks(None, pull, [])
    graph.link_confirmed_prs.assert_not_called()
    store.unique_pr_task_identity.return_value = ("PRI", TaskIdentity("ID-1", ("PRI-1",), "A"))
    service.link_review_tasks(None, pull, [])
    rows, touched = graph.link_confirmed_prs.call_args.args
    assert len(rows) == 1 and rows[0]["evidence"] == ["review_task_key:PRI-1"]
    assert rows[0]["project"] == "PRI" and rows[0]["key"] == "ID-1" and not touched


def test_graph_rejects_partial_project_match_inside_write_transaction():
    driver = MagicMock()
    TaskGraph(driver).link_confirmed_prs([{}], [], latest=False)
    verify = driver.execute_query.call_args.kwargs["result_transformer_"]
    result = MagicMock()
    result.single.return_value = {"linked": 0}
    with pytest.raises(ValueError):
        verify(result)
    result.single.return_value = {"linked": 1}
    assert verify(result) == 1


def test_board_lookup_checks_project_and_only_reads_metadata():
    provider = MagicMock()
    provider.iter_raw.return_value = [{"project": project, "key": key, "aliases": ["APP-7"]}
                                      for project, key in [("APP", "ID-101"), ("OTHER", "ID-1")]]
    provider.normalize_meta.side_effect = lambda raw: raw
    assert missing_board_identities(provider, "APP", {"APP-7"}) == [
        TaskIdentity("ID-101", ("APP-7",), ""),
    ]
    provider.normalize.assert_not_called()


def test_archive_rejects_wrong_repository_and_duplicate_pull_requests():
    item = dict(number=298, url=PR.url, title="Task (PRI-1)", body="", headRefName="", headRefOid=PR.sha)
    with pytest.raises(ValueError, match="repository"):
        read_pulls(io.StringIO(json.dumps(item)), "other/repo")
    with pytest.raises(ValueError, match="duplicate"):
        read_pulls(io.StringIO(json.dumps([item, item])), "team/repo")
    assert read_pulls(io.StringIO(json.dumps(item)), "team/repo")[0].codes == {"PRI-1": {"pr_title"}}


def test_cli_preview_apply_and_public_error(monkeypatch):
    from click.testing import CliRunner
    from reviewer.entrypoints import pr_backfill

    store, graph = MagicMock(), MagicMock()
    store.pr_task_identities.return_value = [TaskIdentity("ID-101", ("APP-7",), "Example")]
    monkeypatch.setattr(pr_backfill, "TaskStore", lambda *a: store)
    graph_factory = MagicMock(return_value=graph)
    monkeypatch.setattr(pr_backfill, "GraphStore", graph_factory)
    monkeypatch.setattr(pr_backfill, "resolve_policy_data", lambda *a: ({}, MagicMock()))
    data = json.dumps(dict(number=298, url=PR.url, title="APP-7: example", body="",
                           headRefName="", headRefOid=PR.sha))
    args = ["--project", "APP", "--repo", PR.repo, "--metadata", "-"]
    runner = CliRunner()
    preview = runner.invoke(pr_backfill.backfill_task_prs, args, input=data)
    assert preview.exit_code == 0 and json.loads(preview.output)["applied"] is False
    graph_factory.assert_not_called()
    applied = runner.invoke(pr_backfill.backfill_task_prs, [*args, "--apply"], input=data)
    assert applied.exit_code == 0 and json.loads(applied.output)["links"] == [
        {"pr": PR.id, "task": "ID-101", "evidence": ["pr_title:APP-7"]},
    ]
    assert graph.driver.execute_query.call_args_list[0].kwargs["rows"][0]["codes"] == ["ID-101", "APP-7"]
    metadata_call = graph.driver.execute_query.call_args_list[1]
    assert "MATCH (p:PR {id:row.id})" in metadata_call.args[0]
    assert "MERGE" not in metadata_call.args[0]
    assert metadata_call.kwargs["rows"][0]["title"] == "APP-7: example"
    graph_factory.side_effect = RuntimeError("credential-for-test")
    failed = runner.invoke(pr_backfill.backfill_task_prs, [*args, "--apply"], input=data)
    assert failed.exit_code != 0 and "credential-for-test" not in failed.output
