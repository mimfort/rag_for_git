from pathlib import Path
import subprocess

from reviewer.services.brief_provenance import GitCheckout
from reviewer.web.task_briefs import ProjectClone, read_brief


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-c", "user.name=Tester", "-c", "user.email=t@example.org",
         "-C", str(root), *args], text=True,
    ).strip()


def test_reads_removed_brief_from_side_branch_at_its_original_commit(tmp_path):
    root = tmp_path
    git(root, "init", "-q", "-b", "main")
    source = root / "example.py"
    source.write_text("default\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "base")
    git(root, "checkout", "-qb", "feature")
    directory = root / "docs/superpowers/briefs"
    directory.mkdir(parents=True)
    file = directory / "2024-01-03-RON-54-fix.md"
    file.write_text("# RON-54\n\n## Relevant code\n- `example.py:1` — Старый код.\n")
    source.write_text("original\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "save actual brief")
    saved_sha = git(root, "rev-parse", "HEAD")
    file.unlink()
    source.write_text("later\n")
    git(root, "commit", "-qam", "remove file")
    git(root, "checkout", "-q", "main")
    clone = ProjectClone("team/repo", "RON", GitCheckout(str(root)), (root,), (git(root, "rev-parse", "HEAD"),))
    brief = read_brief(clone, ["RON-54"])
    assert brief["status"] == "available"
    assert brief["archived_at"] == saved_sha
    assert brief["revision"] == saved_sha
    assert read_brief(clone, ["RON-54"], 0, brief["version"])["lines"] == ["original"]
    assert read_brief(clone, ["RON-5"])["status"] == "missing"
