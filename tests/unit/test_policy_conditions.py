"""Structured permissions: optional IAM conditions and the S3 ``list`` action."""
import pytest
from aws_cdk import App, Stack
from aws_cdk import aws_iam as iam
from aws_cdk.assertions import Template

from cdk_factory.configurations.deployment import DeploymentConfig
from cdk_factory.configurations.resources.lambda_function import LambdaFunctionConfig
from cdk_factory.constructs.lambdas.policies.policy_docs import PolicyDocuments
from cdk_factory.workload.workload_factory import WorkloadConfig

PREFIXES = ["sites/*/public/*", "uploads/*", "_preview/*"]
LIST_WITH_PREFIXES = {
    "s3": "list",
    "bucket": "my-bucket",
    "conditions": {"StringLike": {"s3:prefix": PREFIXES}},
}


def _policy_docs(permissions):
    stack = Stack(App(), "S")
    workload = WorkloadConfig(
        {"workload": {"name": "w", "devops": {"name": "d"}}}
    )
    deployment = DeploymentConfig(
        workload=workload.dictionary,
        deployment={
            "name": "d",
            "environment": "dev",
            "account": "123456789012",
            "region": "us-east-1",
        },
    )
    role = iam.Role(stack, "R", assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"))
    config = LambdaFunctionConfig({"name": "fn", "permissions": permissions})
    docs = PolicyDocuments(
        scope=stack, role=role, lambda_config=config, deployment=deployment
    )
    return stack, docs


def _statements(stack):
    template = Template.from_stack(stack)
    statements = []
    for policy in template.find_resources("AWS::IAM::Policy").values():
        statements += policy["Properties"]["PolicyDocument"]["Statement"]
    return statements


def test_s3_list_with_prefix_condition():
    stack, docs = _policy_docs([LIST_WITH_PREFIXES])
    docs.generate_and_bind_lambda_policy_docs()
    (statement,) = [
        s for s in _statements(stack) if s.get("Action") == "s3:ListBucket"
    ]
    assert statement["Condition"] == {"StringLike": {"s3:prefix": PREFIXES}}
    assert statement["Resource"] == "arn:aws:s3:::my-bucket"


def test_conditions_change_the_sid_so_grants_do_not_collide():
    _, docs = _policy_docs([])
    plain = docs.get_permission_details({"s3": "list", "bucket": "my-bucket"})
    scoped = docs.get_permission_details(LIST_WITH_PREFIXES)
    assert "conditions" not in plain
    assert scoped["sid"] != plain["sid"]
    assert scoped["conditions"] == LIST_WITH_PREFIXES["conditions"]


def test_permission_without_conditions_is_unchanged():
    stack, docs = _policy_docs([{"s3": "read", "bucket": "my-bucket"}])
    details = docs.get_permission_details({"s3": "read", "bucket": "my-bucket"})
    assert "conditions" not in details
    docs.generate_and_bind_lambda_policy_docs()
    assert all("Condition" not in s for s in _statements(stack))


@pytest.mark.parametrize("bad", [{}, "x", {"StringLike": {}}, {"StringLike": "x"}])
def test_bad_conditions_raise(bad):
    _, docs = _policy_docs([])
    with pytest.raises(ValueError):
        docs.get_permission_details(
            {"s3": "list", "bucket": "my-bucket", "conditions": bad}
        ) if bad else docs._validate_conditions(bad)
