"""
``lambda_deploy_role.additional_statements`` adds extra IAM statements to the deploy role.

Used for pipeline post-steps that need more than image updates, such as attaching a
Cognito trigger (``lambda:AddPermission``, ``cognito-idp:UpdateUserPool``).

Maintainers: Eric Wilson
MIT License.  See Project Root for the license information.
"""

from typing import Any, Dict, List, Optional

import pytest
from aws_cdk import App

from cdk_factory.configurations.deployment import DeploymentConfig
from cdk_factory.configurations.stack import StackConfig
from cdk_factory.stack_library.lambda_deploy_role.lambda_deploy_role_stack import (
    LambdaDeployRoleStack,
)
from cdk_factory.workload.workload_factory import WorkloadConfig


def _statements(extra: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    app = App()
    workload = WorkloadConfig(
        {
            "workload": {
                "name": "test-workload",
                "devops": {"name": "test-devops", "account": "111111111111",
                           "region": "us-east-1", "commands": []},
            },
        }
    )
    role: Dict[str, Any] = {"role_name": "DeployRole", "devops_account": "111111111111"}
    if extra is not None:
        role["additional_statements"] = extra
    stack_config = StackConfig(
        {"name": "deploy-role", "module": "lambda_deploy_role_stack", "enabled": True,
         "lambda_deploy_role": role},
        workload=workload.dictionary,
    )
    deployment = DeploymentConfig(
        workload=workload.dictionary,
        deployment={"name": "test-deployment", "environment": "dev",
                    "account": "222222222222", "region": "us-east-1"},
    )
    stack = LambdaDeployRoleStack(app, "TestDeployRole")
    stack.build(stack_config, deployment, workload)
    template = app.synth().get_stack_by_name(stack.stack_name).template
    out: List[Dict[str, Any]] = []
    for res in template["Resources"].values():
        if res["Type"] == "AWS::IAM::Policy":
            out += res["Properties"]["PolicyDocument"]["Statement"]
    return out


def test_default_has_no_additional_statements():
    sids = {s.get("Sid") for s in _statements(None)}
    assert sids == {"SSMReadForLambdaDiscovery", "LambdaImageUpdate",
                    "ECRReadForImageValidation", "ECRAuthToken"}


def test_additional_statements_are_added():
    stmts = _statements([
        {"sid": "CognitoTriggerAttach",
         "actions": ["cognito-idp:DescribeUserPool", "cognito-idp:UpdateUserPool"],
         "resources": ["arn:aws:cognito-idp:us-east-1:222222222222:userpool/*"]},
        {"actions": ["lambda:AddPermission"]},
    ])
    by_sid = {s.get("Sid"): s for s in stmts}
    assert by_sid["CognitoTriggerAttach"]["Action"] == [
        "cognito-idp:DescribeUserPool", "cognito-idp:UpdateUserPool"]
    assert by_sid["CognitoTriggerAttach"]["Resource"] == (
        "arn:aws:cognito-idp:us-east-1:222222222222:userpool/*")
    assert by_sid["Additional2"]["Action"] == "lambda:AddPermission"
    assert by_sid["Additional2"]["Resource"] == "*"


def test_additional_statement_without_actions_is_rejected():
    with pytest.raises(ValueError, match="additional_statements\\[0\\]"):
        _statements([{"resources": ["*"]}])
