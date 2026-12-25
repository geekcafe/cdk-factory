"""
Nested stacks keep the stage settings.

With ``nested_stacks.enabled`` the Stage is created by ``_build_with_nested_stacks``. It
must carry the same settings the non-nested path builds from ``deploy_options`` (access
log, logging level, data trace, metrics, tracing, throttling). A config without
``deploy_options`` keeps the bare stage it always had.

Maintainers: Eric Wilson
MIT License.  See Project Root for the license information.
"""

from typing import Any, Dict, Optional
from unittest.mock import patch

from aws_cdk import App

from cdk_factory.configurations.deployment import DeploymentConfig
from cdk_factory.configurations.stack import StackConfig
from cdk_factory.stack_library.api_gateway.api_gateway_stack import ApiGatewayStack
from cdk_factory.workload.workload_factory import WorkloadConfig
from utils.synth_test_utils import get_resources_by_type

DEPLOY_OPTIONS = {
    "data_trace_enabled": False,
    "metrics_enabled": True,
    "tracing_enabled": True,
    "throttling_rate_limit": 100,
    "throttling_burst_limit": 200,
}

ROUTES = [
    {"path": "/v3/users", "method": "GET", "lambda_name": "get-users", "authorization_type": "COGNITO"},
    {"path": "/v3/files", "method": "GET", "lambda_name": "get-files", "authorization_type": "COGNITO"},
]
FOLDERS = {"get-users": "users", "get-files": "files"}


def _stage(nested: bool, deploy_options: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Synthesize the API stack and return the Stage properties of the parent template."""
    app = App()
    workload = WorkloadConfig(
        {
            "workload": {
                "name": "test-workload",
                "devops": {"name": "test-devops", "account": "123456789012",
                           "region": "us-east-1", "commands": []},
            },
        }
    )
    api: Dict[str, Any] = {
        "name": "test-api",
        "api_type": "REST",
        "endpoint_types": ["REGIONAL"],
        "stage_name": "prod",
        "cognito_authorizer": {
            "name": "CognitoAuth",
            "user_pool_arn": "arn:aws:cognito-idp:us-east-1:123456789012:userpool/us-east-1_TestPool",
        },
    }
    if deploy_options is not None:
        api["deploy_options"] = deploy_options
    if nested:
        api["nested_stacks"] = {"enabled": True, "grouping": {"users": ["users"], "files": ["files"]}}
    stack_config = StackConfig(
        {
            "name": "api-gateway-test",
            "module": "api_gateway_library_module",
            "enabled": True,
            "ssm": {
                "namespace": "test/api-gateway",
                "auto_export": True,
                "imports": {"lambda_namespace": "test/lambdas", "cognito_namespace": "test/cognito"},
            },
            "api_gateway": api,
        },
        workload=workload.dictionary,
    )
    deployment = DeploymentConfig(
        workload=workload.dictionary, deployment={"name": "test-deployment", "environment": "dev"}
    )
    stack = ApiGatewayStack(app, "TestStageSettings")
    with (
        patch.object(stack, "_resolve_lambda_folder", side_effect=lambda n: FOLDERS.get(n, "")),
        patch.object(stack, "_discover_routes_from_dependencies", return_value=[dict(r) for r in ROUTES]),
    ):
        stack.build(stack_config, deployment, workload)
    template = app.synth().get_stack_by_name(stack.stack_name).template
    (stage,) = get_resources_by_type(template, "AWS::ApiGateway::Stage")
    return stage["resource"]["Properties"] if "resource" in stage else stage["Properties"]


def _settings(properties: Dict[str, Any]) -> Dict[str, Any]:
    """The parts of a Stage that the deploy options decide (not ids or descriptions)."""
    access = properties.get("AccessLogSetting") or {}
    return {
        "MethodSettings": properties.get("MethodSettings"),
        "TracingEnabled": properties.get("TracingEnabled"),
        "AccessLogFormat": access.get("Format"),
        "HasAccessLogDestination": "DestinationArn" in access,
    }


def test_nested_and_non_nested_stages_have_the_same_settings():
    nested = _settings(_stage(True, DEPLOY_OPTIONS))
    flat = _settings(_stage(False, DEPLOY_OPTIONS))
    assert nested == flat
    (method,) = nested["MethodSettings"]
    assert method["ThrottlingRateLimit"] == 100
    assert method["ThrottlingBurstLimit"] == 200
    assert method["MetricsEnabled"] is True
    assert method["DataTraceEnabled"] is False
    assert method["LoggingLevel"] == "ERROR"
    assert (method["HttpMethod"], method["ResourcePath"]) == ("*", "/*")
    assert nested["TracingEnabled"] is True
    assert nested["HasAccessLogDestination"] and nested["AccessLogFormat"]


def test_a_nested_stage_without_deploy_options_is_unchanged():
    properties = _stage(True, None)
    assert "MethodSettings" not in properties
    assert "TracingEnabled" not in properties
    assert "AccessLogSetting" not in properties
    assert properties["StageName"] == "prod"
