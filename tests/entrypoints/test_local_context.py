"""Local solve-task grounding uses only policy-allowed working-tree files."""
import json
import os
import subprocess

from click.testing import CliRunner

from reviewer.entrypoints.cli import cli


def test_local_context_excludes_paths_before_they_are_opened(tmp_path, monkeypatch):
    from reviewer.retrieval import local_lexical

    root = tmp_path / "repo"
    root.mkdir()
    (root / "generated").mkdir()
    (root / "private").mkdir()
    (root / "src").mkdir()
    (root / "tracked").mkdir()
    (root / ".review.yml").write_text("paths:\n  ignore:\n    - generated\n    - '*.gen.py'\n")
    (root / ".gitignore").write_text("private/\n")
    (root / "generated" / "codec.py").write_text("normalize_region_slug = 'generated'\n")
    (root / "src" / "codec.gen.py").write_text("normalize_region_slug = 'generated-glob'\n")
    (root / "private" / "codec.py").write_text("normalize_region_slug = 'private'\n")
    (root / "src" / "codec.py").write_text(
        "def normalize_region_slug(value):\n    return value.upper()\n"
    )
    (root / "src" / "registry.py").write_text(
        "from .codec import normalize_region_slug\n\n"
        "def save_region(value, registry):\n"
        "    registry[normalize_region_slug(value)] = value\n"
    )
    (root / "tracked" / "via-directory.py").write_text("normalize_region_slug = 'outside'\n")
    (root / "src" / "nonregular.py").touch()
    outside = tmp_path / "outside.py"
    outside.write_text("normalize_region_slug = 'outside'\n")
    (root / "escape.py").symlink_to(outside)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    outside_tree = tmp_path / "outside_directory"
    (root / "tracked").rename(outside_tree)
    (root / "tracked").symlink_to(outside_tree, target_is_directory=True)
    if hasattr(os, "mkfifo"):
        (root / "src" / "nonregular.py").unlink()
        os.mkfifo(root / "src" / "nonregular.py")
    (root / "src" / "codec.py").write_text(
        "def normalize_region_slug(value):\n    return value.strip().lower()\n"
    )

    opened = set()
    original = local_lexical._read_text

    def track_read(path, *args, **kwargs):
        relative = path.relative_to(root).as_posix()
        opened.add(relative)
        assert relative not in {
            "generated/codec.py", "src/codec.gen.py", "private/codec.py", "escape.py",
            "tracked/via-directory.py",
        }
        assert not hasattr(os, "mkfifo") or relative != "src/nonregular.py"
        return original(path, *args, **kwargs)

    monkeypatch.setattr(local_lexical, "_read_text", track_read)
    result = CliRunner().invoke(cli, ["local-context", "--path", str(root), "normalize_region_slug"])
    assert result.exit_code == 0, (result.output, result.exception)
    output = json.loads(result.output)
    assert output["source"] == "working_tree"
    assert output["mode"] == "lexical"
    files = {hit["path"]: hit["lines"] for hit in output["files"]}
    assert files == {
        "src/codec.py": [
            {"line": 1, "text": "def normalize_region_slug(value):"},
            {"line": 2, "text": "    return value.strip().lower()"},
        ],
        "src/registry.py": [
            {"line": 1, "text": "from .codec import normalize_region_slug"},
            {"line": 2, "text": ""},
            {"line": 3, "text": "def save_region(value, registry):"},
            {"line": 4, "text": "    registry[normalize_region_slug(value)] = value"},
        ],
    }
    assert set(files) <= opened


def test_local_context_bounds_results_and_rejects_malformed_local_policy(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    for i in range(24):
        (tmp_path / f"module-{i:02}.py").write_text("region_slug = 'fixture'\n")
    args = ["local-context", "--path", str(tmp_path), "region_slug"]
    result = CliRunner().invoke(cli, args)
    assert result.exit_code == 0
    data = json.loads(result.output)
    assert data["candidate_count"] == 20
    assert [row["path"] for row in data["files"]] == [f"module-{i:02}.py" for i in range(5)]

    policy = tmp_path / ".review.yml"
    policy.write_text("paths:\n  ignore: generated\n")
    refused = CliRunner().invoke(cli, args)
    assert refused.exit_code != 0
    assert "paths.ignore" in refused.output
    assert "fixture" not in refused.output


def test_local_context_bounds_opened_files_and_visible_lines(tmp_path, monkeypatch):
    from reviewer.retrieval import local_lexical

    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "a_large.py").write_text("needle " * 100)
    (tmp_path / "b_match.py").write_text("needle = True\n" * 10)
    (tmp_path / "z_later.py").write_text("needle = False\n")
    monkeypatch.setattr(local_lexical, "_MAX_FILE_BYTES", 220)
    monkeypatch.setattr(local_lexical, "_MAX_SCANNED_FILES", 2)

    args = ["local-context", "--path", str(tmp_path), "needle"]
    result = CliRunner().invoke(cli, args)
    assert result.exit_code == 0
    data = json.loads(result.output)
    assert data["truncated"] is True
    assert [row["path"] for row in data["files"]] == ["b_match.py"]
    assert [row["line"] for row in data["files"][0]["lines"]] == [1, 2, 3, 4]
    invalid = CliRunner().invoke(cli, [*args, "second", "third", "fourth"])
    assert invalid.exit_code == 1
