"""
Dry-run tests for ``DockerLambdaUpdater``.

Regression: both dry-run summaries referenced names left over from a
``namespace`` → ``ssm_prefix`` rename (``namespaces`` in config mode,
``namespace`` in direct namespace mode) and raised ``NameError`` whenever
``--dry-run`` was used. The pipeline post-step does not use dry-run, so this
only surfaced for developers.

SSM is simulated with moto; dry-run never calls the Lambda API.
"""

import boto3
import pytest
from moto import mock_aws

from cdk_factory.utilities.docker_lambda_updater import DockerLambdaUpdater

REGION = "us-east-1"
ACCOUNT = "123456789012"
PREFIX = "acme-saas/dev"
REPO = "acme/v3/core-services"
FN_ARN = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:my-fn"


@pytest.fixture
def ssm():
    with mock_aws():
        client = boto3.client("ssm", region_name=REGION)
        yield client


def _updater(ssm_client, **kwargs) -> DockerLambdaUpdater:
    updater = DockerLambdaUpdater(
        account=ACCOUNT, region=REGION, dry_run=True, **kwargs
    )
    # Route all clients to the moto-backed region; skip cross-account role logic.
    updater._get_ssm_client = lambda *a, **k: ssm_client  # type: ignore[method-assign]
    updater._get_lambda_client = lambda *a, **k: boto3.client(  # type: ignore[method-assign]
        "lambda", region_name=REGION
    )
    updater._get_caller_account = lambda: ACCOUNT  # type: ignore[method-assign]
    return updater


class TestConfigModeDryRun:
    def test_ssm_prefix_deployment_prints_summary(self, ssm, capsys):
        safe_repo = REPO.replace("/", "-")
        ssm.put_parameter(
            Name=f"/{PREFIX}/ecr/{safe_repo}/my-fn/arn", Value=FN_ARN, Type="String"
        )

        result = _updater(ssm)._process_deployment_entry(
            {"account": ACCOUNT, "region": REGION, "ssm_prefix": PREFIX}, REPO, 0
        )

        assert result["discovered"] == 1
        assert [d["status"] for d in result["details"]] == ["dry_run"]
        assert f"Namespace '{PREFIX}': 1 Docker Lambda(s) discovered" in (
            capsys.readouterr().out
        )

    def test_legacy_ssm_parameter_deployment_labels_with_parameter(self, ssm, capsys):
        param = f"/{PREFIX}/lambda/my-fn/arn"
        ssm.put_parameter(Name=param, Value=FN_ARN, Type="String")

        result = _updater(ssm)._process_deployment_entry(
            {"account": ACCOUNT, "region": REGION, "ssm_parameter": param}, REPO, 0
        )

        assert [d["status"] for d in result["details"]] == ["dry_run"]
        assert f"Namespace '{param}': 1 Docker Lambda(s) discovered" in (
            capsys.readouterr().out
        )


class TestNamespaceModeDryRun:
    def test_refresh_dry_run_prints_summary(self, ssm, capsys):
        ssm.put_parameter(
            Name=f"/{PREFIX}/ecr/some-repo/my-fn/arn", Value=FN_ARN, Type="String"
        )

        result = _updater(ssm, ssm_namespace=PREFIX, refresh=True)._run_namespace_mode()

        assert result["discovered"] == 1
        assert [d["status"] for d in result["details"]] == ["dry_run"]
        assert f"Namespace '{PREFIX}': 1 Docker Lambda(s) discovered" in (
            capsys.readouterr().out
        )
