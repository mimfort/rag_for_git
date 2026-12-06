"""Reconcile local task graph edges from saved GitHub pull request metadata."""
from __future__ import annotations

import json
import re
from contextlib import closing
from typing import TextIO

import click

from reviewer.config.layers import resolve_policy_data
from reviewer.config.settings import Settings
from reviewer.graph.store import GraphStore
from reviewer.tasks.boards import make_board_provider
from reviewer.tasks.graph import PRRef, TaskGraph
from reviewer.tasks.pr_evidence import PullEvidence, TaskIdentity, plan_links, task_evidence
from reviewer.tasks.store import TaskStore


def read_pulls(file: TextIO, repo: str) -> list[PullEvidence]:
    data = json.load(file)
    records = [data] if isinstance(data, dict) else data
    if not isinstance(records, list):
        raise ValueError("Expected gh pr view/list JSON.")
    pulls = []
    seen = set()
    for item in records:
        if not isinstance(item, dict):
            raise ValueError("Invalid pull request metadata.")
        number = item.get("number")
        if type(number) is not int or not 1 <= number <= 2_147_483_647 or number in seen:
            raise ValueError("Invalid or duplicate pull request number.")
        seen.add(number)
        url = f"https://github.com/{repo}/pull/{number}"
        sha = item.get("headRefOid")
        if not isinstance(item.get("url"), str) or item["url"].lower() != url:
            raise ValueError("Pull request URL does not match the repository and number.")
        if not isinstance(sha, str) or not re.fullmatch(r"[a-fA-F0-9]{40}|[a-fA-F0-9]{64}", sha):
            raise ValueError("Missing or invalid headRefOid.")
        for field in ("title", "body", "headRefName"):
            if not isinstance(item.get(field), str):
                raise ValueError(f"Missing text field {field}.")
        title = item["title"]
        codes = task_evidence(title, item["body"], item["headRefName"])
        pulls.append(PullEvidence(PRRef(repo, number, url, sha), title, codes))
    return pulls


def missing_board_identities(provider, project: str, codes: set[str]) -> list[TaskIdentity]:
    """Read the scoped board listing once. Normalizing metadata never embeds tasks."""
    matches = []
    for raw in provider.iter_raw(project, None):
        task = provider.normalize_meta(raw)
        if task.get("project") != project or not task.get("key"):
            continue
        key = task["key"]
        aliases = tuple(task.get("aliases") or ())
        if codes.intersection(code.upper() for code in (key, *aliases)):
            matches.append(TaskIdentity(key, aliases, task.get("title") or ""))
    return matches


@click.command("backfill-task-prs")
@click.option("--repo", required=True, help="GitHub owner/repository owning the PRs.")
@click.option("--project", required=True, help="Exact board project stored in the local index.")
@click.option("--metadata", required=True, type=click.File("r", encoding="utf-8"),
              help="Saved gh pr view/list JSON or - for stdin.")
@click.option("--board", help="Optionally read missing identities from this configured board provider.")
@click.option("--apply", is_flag=True, help="Write confirmed edges to local Neo4j.")
def backfill_task_prs(repo: str, project: str, metadata: TextIO, board: str | None, apply: bool):
    """Preview or restore confirmed task/PR links without embeddings.

    Export GitHub metadata with gh pr list --state all --repo OWNER/REPO
    --json number,url,title,body,headRefName,headRefOid. Use --limit for older PRs.
    Without --board the import runs offline against local storage.
    """
    repo = repo.lower()
    if not re.fullmatch(r"[a-z0-9_.-]+/[a-z0-9_.-]+", repo) or any(
        p in {".", ".."} for p in repo.split("/")
    ):
        raise click.ClickException("Expected a GitHub owner/repository.")
    if not project.strip():
        raise click.ClickException("Expected a nonempty board project.")
    try:
        pulls = read_pulls(metadata, repo)
    except (ValueError, UnicodeError) as exc:
        # JSON and input values may contain credentials; messages never echo them.
        message = "Invalid GitHub metadata JSON." if isinstance(exc, (json.JSONDecodeError, UnicodeError)) else str(exc)
        raise click.ClickException(message) from None

    try:
        settings = Settings()
        policy, meta = resolve_policy_data(repo, "HEAD", lambda _: None)
        config = policy.get("task_board") or {}
        if meta.sources.get("task_board") == f"home:repos/{repo}.yml":
            if config.get("project") and config["project"] != project:
                raise click.ClickException("Project conflicts with the configured repository board.")
            if board and config.get("type") and config["type"] != board:
                raise click.ClickException("Provider conflicts with the configured repository board.")

        codes = {code for pull in pulls for code in pull.codes}
        with closing(TaskStore(settings.pg_dsn)) as store:
            identities = store.pr_task_identities(project, codes)
            known = {code.upper() for task in identities for code in (task.key, *task.aliases)}
            missing = codes - known
            if board and missing:
                provider = make_board_provider(settings, board, provider_options=config.get("options"))
                if provider is None:
                    raise click.ClickException("Board provider is unavailable.")
                with closing(provider):
                    extra = missing_board_identities(provider, project, missing)
                if extra:
                    if store.foreign_canonical_keys(project, [task.key for task in extra]):
                        raise click.ClickException("Board and local index disagree about a canonical key.")
                    identities.extend(extra)
        rows, skipped = plan_links(project, pulls, identities)
        if apply and pulls:
            with closing(GraphStore(settings.neo4j_uri, settings.neo4j_user,
                                    settings.neo4j_password)) as graph:
                tasks = TaskGraph(graph.driver)
                tasks.link_confirmed_prs(rows, [], latest=False)
                tasks.fill_pr_metadata([(pull.pr, pull.title) for pull in pulls])
    except click.ClickException:
        raise
    except Exception as exc:
        raise click.ClickException(f"Task link reconciliation failed ({type(exc).__name__}).") from None

    report = {"applied": apply, "pulls": len(pulls),
              "links": [{"pr": r["pid"], "task": r["key"], "evidence": r["evidence"]} for r in rows],
              "skipped": skipped}
    click.echo(json.dumps(report, ensure_ascii=False))
