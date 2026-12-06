"""Named tasks in a pull request's own metadata, with evidence for each match."""
from __future__ import annotations

import re
from dataclasses import dataclass

from reviewer.metrics.brief_quality.briefs import _fenced_lines
from reviewer.tasks.graph import PRRef

# Only structural task declarations qualify in prose. A reference in an example,
# a log, acceptance criteria, or a paragraph about another issue is insufficient.
_CODE = r"[A-Z][A-Z0-9_]*-\d+"
_SEPARATOR = r"(?:\s*[,;/&+]\s*|\s+(?:and|и)\s+|\s+)"
_CODES = rf"{_CODE}(?:{_SEPARATOR}{_CODE})*"
_LEADING = re.compile(rf"^[\[(]?({_CODES})(?![\w])", re.I)
_TITLE_SUFFIX = re.compile(rf"[\[(]({_CODES})[\])]\s*$", re.I)
_TITLE_SCOPE = re.compile(rf"^\w+\(({_CODES})\)!?:", re.I)
_RELEASE = re.compile(rf"(?<!\w)(?:release|релиз(?:а|у|е|ом)?)\s*[:\s]\s*({_CODES})(?![\w])", re.I)
_DECLARATION = re.compile(
    r"^(?:tasks?|задач[аи]|fix(?:es|ed)?|clos(?:e|es|ed)|resolv(?:e|es|ed)|"
    r"implements?|реализует|закрывает)(?:\s*:\s*|\s+)", re.I,
)
_CHANGE_SECTIONS = {"изменения", "что изменилось", "что сделано", "задачи", "summary",
                    "changes", "tasks", "implementation", "реализация"}
_LABEL_LINK = re.compile(rf"\[({_CODE})\]\(https?://[^\s)]+\)", re.I)
_CODE_RX = re.compile(_CODE, re.I)


@dataclass(frozen=True)
class PullEvidence:
    pr: PRRef
    title: str
    codes: dict[str, set[str]]


def task_evidence(title: str, body: str, branch: str, explicit: str = "") -> dict[str, set[str]]:
    """Return exact codes in task labels, task branches and implementation bullets."""
    found: dict[str, set[str]] = {}

    def add(source: str, match: re.Match | None) -> None:
        if match:
            for code in _CODE_RX.findall(match[1]):
                found.setdefault(code.upper(), set()).add(source)

    title = title.strip()
    for rx in (_LEADING, _TITLE_SCOPE, _TITLE_SUFFIX, _RELEASE):
        add("pr_title", rx.search(title))
    # A branch segment starting with a task key is a task branch; numeric PR
    # references and embedded substrings have no task identity.
    if not branch.lower().startswith(("dependabot/", "renovate/", "revert/")):
        segment = branch.rsplit("/", 1)[-1]
        branch_key = _LEADING.match(segment)
        if branch_key and (not segment[branch_key.end():] or segment[branch_key.end()] == "-"):
            add("pr_branch", branch_key)
    body = re.sub(r"<!--.*?(?:-->|$)", "", body, flags=re.S)
    section = ""
    for line, fenced in _fenced_lines(body):
        stripped = line.strip()
        if fenced or line.startswith(("    ", "\t")) or stripped.startswith(">"):
            continue
        if re.match(r"^#{1,6}\s", stripped):
            section = stripped.lstrip("# ").rstrip(":").casefold()
            continue
        bullet = re.match(r"^[-*+]\s+", stripped)
        content = stripped[bullet.end():] if bullet else stripped
        content = _LABEL_LINK.sub(r"\1", content).replace("**", "").strip()
        declaration = _DECLARATION.match(content)
        if declaration and (not section or section in _CHANGE_SECTIONS):
            add("pr_body", _LEADING.match(content[declaration.end():]))
        elif bullet and section in _CHANGE_SECTIONS:
            # «- KEY. Implemented ...», as opposed to «- KEY remains blocked».
            match = _LEADING.match(content)
            if match and re.match(r"^\s*(?:$|[.:–—]|-\s)", content[match.end():]):
                add("pr_body", match)
    if explicit and len(explicit) <= 256:
        found.setdefault(explicit, set()).add("review_task_key")
    return found


@dataclass(frozen=True)
class TaskIdentity:
    key: str
    aliases: tuple[str, ...]
    title: str


def plan_links(project: str, pulls: list[PullEvidence], identities: list[TaskIdentity]) -> tuple[list, list]:
    """Resolve each code to exactly one project-scoped board identity."""
    owners: dict[str, dict[str, TaskIdentity]] = {}
    for task in identities:
        for code in (task.key, *task.aliases):
            owners.setdefault(code.upper(), {})[task.key] = task
    rows = []
    skipped = []
    for pull in pulls:
        by_task: dict[str, dict] = {}
        for code, sources in pull.codes.items():
            matches = owners.get(code.upper(), {})
            if len(matches) != 1:
                reason = "ambiguous" if matches else "unknown"
                skipped.append({"pr": pull.pr.id, "code": code, "reason": reason})
                continue
            task = next(iter(matches.values()))
            pr = pull.pr
            row = by_task.setdefault(task.key, {
                "key": task.key, "codes": [task.key, *task.aliases], "task_title": task.title,
                "project": project, "pid": pr.id, "repo": pr.repo, "number": pr.number,
                "url": pr.url, "sha": pr.sha, "title": pull.title,
                "evidence": [],
            })
            row["evidence"].extend(f"{source}:{code}" for source in sorted(sources))
        rows.extend(by_task.values())
    return rows, skipped
