"""
Nested route groups: ``nested_stacks.lambda_permission_mode``.

``per_route`` (default) keeps today's output: per route, CDK's method permission,
its test-invoke copy and cdk-factory's own scoped permission. A Lambda serving
many routes can then pass the 20KB Lambda resource-policy limit.

``per_function`` grants one ``{api-id}/*/*/*`` permission per Lambda per group.

Maintainers: Eric Wilson
MIT License.  See Project Root for the license information.
"""

import json
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import patch

import pytest
from aws_cdk import App

from cdk_factory.configurations.deployment import DeploymentConfig
from cdk_factory.configurations.resources.api_gateway import ApiGatewayConfig
from cdk_factory.configurations.stack import StackConfig
from cdk_factory.stack_library.api_gateway.api_gateway_stack import ApiGatewayStack
from cdk_factory.workload.workload_factory import WorkloadConfig

# One Lambda behind six routes, one Lambda behind one route
ROUTES = [
    {"path": "/v3/admin/tenants", "method": "GET", "lambda_name": "admin"},
    {"path": "/v3/admin/tenants", "method": "POST", "lambda_name": "admin"},
    {"path": "/v3/admin/tenants/{id}", "method": "GET", "lambda_name": "admin"},
    {"path": "/v3/admin/tenants/{id}", "method": "PUT", "lambda_name": "admin"},
    {"path": "/v3/admin/tenants/{id}", "method": "DELETE", "lambda_name": "admin"},
    {"path": "/v3/admin/tenants/{id}/users", "method": "GET", "lambda_name": "admin"},
    {"path": "/v3/files", "method": "GET", "lambda_name": "files"},
]
FOLDERS = {"admin": "admin", "files": "files"}


def _from_template(template: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [
        r["Properties"]
        for r in template.get("Resources", {}).values()
        if r.get("Type") == "AWS::Lambda::Permission"
    ]


def _permissions(mode: Optional[str]) -> List[Dict[str, Any]]:
    """Synthesize a nested API and return every Lambda permission in all templates."""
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
    nested: Dict[str, Any] = {"enabled": True, "grouping": {"admin": ["admin"], "files": ["files"]}}
    if mode is not None:
        nested["lambda_permission_mode"] = mode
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
            "api_gateway": {
                "name": "test-api",
                "api_type": "REST",
                "endpoint_types": ["REGIONAL"],
                "stage_name": "prod",
                "cognito_authorizer": {
                    "name": "CognitoAuth",
                    "user_pool_arn": "arn:aws:cognito-idp:us-east-1:123456789012:userpool/us-east-1_TestPool",
                },
                "nested_stacks": nested,
            },
        },
        workload=workload.dictionary,
    )
    deployment = DeploymentConfig(
        workload=workload.dictionary, deployment={"name": "test-deployment", "environment": "dev"}
    )
    stack = ApiGatewayStack(app, "TestPermissionMode")
    with (
        patch.object(stack, "_resolve_lambda_folder", side_effect=lambda n: FOLDERS.get(n, "")),
        patch.object(stack, "_discover_routes_from_dependencies", return_value=[dict(r) for r in ROUTES]),
    ):
        stack.build(stack_config, deployment, workload)
    assembly = app.synth()
    found: List[Dict[str, Any]] = []
    for path in Path(assembly.directory).glob("*.template.json"):
        found += _from_template(json.loads(path.read_text()))
    return found


def test_default_is_per_route_and_unchanged():
    perms = _permissions(None)
    # 7 routes x (method permission + test-invoke copy + scoped CfnPermission)
    assert len(perms) == 21


def test_per_function_grants_one_permission_per_lambda():
    perms = _permissions("per_function")
    assert len(perms) == 2
    for perm in perms:
        assert perm["Action"] == "lambda:InvokeFunction"
        assert perm["Principal"] == "apigateway.amazonaws.com"
        # API-wide but bound to this API: .../{api-id}/*/*/*
        assert "/*/*/*" in json.dumps(perm["SourceArn"])


def test_invalid_mode_is_rejected():
    config = ApiGatewayConfig({"nested_stacks": {"enabled": True, "lambda_permission_mode": "bogus"}})
    with pytest.raises(ValueError, match="lambda_permission_mode"):
        _ = config.lambda_permission_mode
