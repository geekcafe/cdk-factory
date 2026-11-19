"""
Unit tests for CdkDeploymentCommand.select_operation and its destroy sub-menu.

Ported from the Aplos-NCA-SaaS-IaC repo, whose deploy.py became a thin wrapper
and no longer owns this logic. Interactive prompts are stubbed; no AWS.
"""

from unittest.mock import patch

import pytest

from cdk_factory.commands.deployment_command import CdkDeploymentCommand

DESTROY_OPTIONS = ["Pipeline", "Target Resources"]


@pytest.fixture
def command(tmp_path):
    """A command instance that skips the heavy __init__ (no config loading)."""
    with patch.object(CdkDeploymentCommand, "__init__", lambda self: None):
        instance = CdkDeploymentCommand()
    instance.script_dir = tmp_path
    return instance


def _select(command, *indexes):
    """Run select_operation with _interactive_select returning the given indexes in order."""
    with patch.object(
        command, "_interactive_select", side_effect=list(indexes)
    ) as mock_select, patch.object(command, "_print"):
        return command.select_operation(), mock_select


@pytest.mark.parametrize("index,expected", [(0, "synth"), (1, "deploy"), (2, "diff")])
def test_non_destroy_operation_returns_without_submenu(command, index, expected):
    result, mock_select = _select(command, index)

    assert result == expected
    mock_select.assert_called_once()


def test_destroy_pipeline_returns_destroy(command):
    result, mock_select = _select(command, 3, 0)

    assert result == "destroy"
    assert mock_select.call_args_list[-1].args == (
        "Select destroy target:",
        DESTROY_OPTIONS,
    )


def test_destroy_target_resources_returns_destroy_target(command):
    result, _ = _select(command, 3, 1)

    assert result == "destroy-target"


def test_escape_in_destroy_submenu_exits(command):
    with patch.object(
        command, "_interactive_select", side_effect=[3, SystemExit(1)]
    ), patch.object(command, "_print"):
        with pytest.raises(SystemExit) as exc_info:
            command.select_operation()

    assert exc_info.value.code == 1
