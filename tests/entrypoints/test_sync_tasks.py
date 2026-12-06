from unittest.mock import patch

import pytest
from click.testing import CliRunner

from reviewer.entrypoints.cli import cli


@pytest.mark.parametrize(("extra", "branch", "result", "exit_code"), [
    ([], None, {"similarity": [{"status": "updated", "edges": 3}]}, 0),
    (["--branch", "dev"], "dev", {"status": "error", "reason": "Unknown board"}, 1),
    ([], None, {"similarity": [{"status": "unavailable"}]}, 1),
    ([], None, {"similarity": [{"status": "skipped"}]}, 1),
    ([], None, {"failed": 1, "warnings": ["Embedding unavailable"]}, 1),
])
def test_sync_tasks_uses_repo_board_policy_and_closes_components(extra, branch, result, exit_code):
    with patch("reviewer.entrypoints.cli.build_components") as build, patch("reviewer.mcp.service.MCPReviewService") as service:
        service.return_value.sync_board.return_value = result
        call = CliRunner().invoke(cli, ["sync-tasks", "--repo", "acme/example", *extra])

    assert call.exit_code == exit_code
    service.return_value.sync_board.assert_called_once_with(repo="acme/example", branch=branch)
    build.return_value.close.assert_called_once()
    assert next(iter(result)) in call.output
