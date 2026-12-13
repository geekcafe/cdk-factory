"""Lambda log group retention: per function, deployment default, then 30 days."""
import pytest
from aws_cdk import aws_logs as logs

from cdk_factory.configurations.deployment import DeploymentConfig
from cdk_factory.configurations.resources.lambda_function import LambdaFunctionConfig
from cdk_factory.utilities.lambda_function_utilities import LambdaFunctionUtilities
from cdk_factory.workload.workload_factory import WorkloadConfig


def _utils(deployment_extra=None):
    workload = WorkloadConfig({"workload": {"name": "w", "devops": {"name": "d"}}})
    deployment = DeploymentConfig(
        workload=workload.dictionary,
        deployment={"name": "d", "environment": "dev", **(deployment_extra or {})},
    )
    return LambdaFunctionUtilities(deployment, workload)


def test_default_stays_30_days():
    retention = _utils()._log_retention(LambdaFunctionConfig({"name": "f"}))
    assert retention == logs.RetentionDays.ONE_MONTH


def test_deployment_default_applies():
    utils = _utils({"lambda_log_retention_days": 90})
    assert utils._log_retention(LambdaFunctionConfig({"name": "f"})) == (
        logs.RetentionDays.THREE_MONTHS
    )


def test_function_overrides_deployment():
    utils = _utils({"lambda_log_retention_days": 90})
    config = LambdaFunctionConfig({"name": "f", "log_retention_days": 7})
    assert utils._log_retention(config) == logs.RetentionDays.ONE_WEEK


def test_unsupported_value_is_rejected():
    config = LambdaFunctionConfig({"name": "f", "log_retention_days": 45})
    with pytest.raises(ValueError, match="not supported"):
        _utils()._log_retention(config)
