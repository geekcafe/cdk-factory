"""
End-to-end regression test for the decoupled SQS pattern.

A standalone queue config (with a DLQ) is built by ``SQSStack``; a worker Lambda
consumes it through a ``triggers`` entry and a producer Lambda sends to it through a
``permissions`` entry. Both Lambdas resolve the queue through ``queue_ssm_path``, so
the template holds CloudFormation SSM references and no live AWS calls are made.
"""

import json

import pytest
from aws_cdk import App, Environment
from aws_cdk.assertions import Match, Template

from cdk_factory.configurations.deployment import DeploymentConfig
from cdk_factory.configurations.stack import StackConfig
from cdk_factory.configurations.workload import WorkloadConfig
from cdk_factory.stack_library.aws_lambdas.lambda_stack import LambdaStack
from cdk_factory.stack_library.simple_queue_service.sqs_stack import SQSStack

QUEUE_NAME = "test-workload-test-site-deletion"
SSM_NAMESPACE = "test-workload/test/sqs"
QUEUE_ARN_SSM = f"/{SSM_NAMESPACE}/{QUEUE_NAME}/arn"


@pytest.fixture
def deployment_config():
    return DeploymentConfig(
        workload={"name": "test-workload"},
        deployment={
            "name": "test-deployment",
            "account": "123456789012",
            "region": "us-east-1",
            "environment": "test",
        },
    )


@pytest.fixture
def workload_config():
    return WorkloadConfig(config={"name": "test-workload", "devops": {"name": "d"}})


def _env():
    return Environment(account="123456789012", region="us-east-1")


def _statements(template: Template):
    out = []
    for policy in template.find_resources("AWS::IAM::Policy").values():
        out.extend(policy["Properties"]["PolicyDocument"]["Statement"])
    return out


def _actions(statement):
    actions = statement.get("Action", [])
    return [actions] if isinstance(actions, str) else list(actions)


def _lambda_template(app, deployment_config, workload_config, resource) -> Template:
    stack_config = StackConfig(
        stack={"name": f"{resource['name']}-stack", "resources": [resource]},
        workload={"name": "test-workload"},
    )
    stack = LambdaStack(scope=app, id=f"{resource['name']}-stack", env=_env())
    stack.build(
        stack_config=stack_config,
        deployment=deployment_config,
        workload=workload_config,
    )
    return Template.from_stack(stack)


def _function(name: str, **extra) -> dict:
    resource = {
        "name": name,
        "src": "tests/unit/files/lambda",
        "handler": "app.lambda_handler",
        "runtime": "python3.11",
        "timeout": 30,
        "memory_size": 256,
        "environment_variables": [],
    }
    resource.update(extra)
    return resource


class TestDecoupledSqsEndToEnd:
    def test_standalone_queue_and_dlq(
        self, tmp_path, deployment_config, workload_config
    ):
        (tmp_path / "site-deletion.json").write_text(
            json.dumps(
                {
                    "name": "{{WORKLOAD_NAME}}-{{DEPLOYMENT_NAMESPACE}}-site-deletion",
                    "type": "standard",
                    "visibility_timeout_seconds": 900,
                    "message_retention_period_days": 4,
                    "delay_seconds": 0,
                    "dead_letter_queue": {
                        "name": "{{WORKLOAD_NAME}}-{{DEPLOYMENT_NAMESPACE}}-site-deletion-dlq",
                        "max_receive_count": 3,
                        "message_retention_period_days": 14,
                    },
                }
            )
        )
        stack_config = StackConfig(
            stack={
                "name": "sqs",
                "module": "sqs_stack",
                "queue_config_dir": str(tmp_path),
                "ssm": {"namespace": SSM_NAMESPACE},
            },
            workload={"name": "test-workload"},
        )
        stack = SQSStack(App(), "sqs-stack", env=_env())
        stack.build(
            stack_config=stack_config,
            deployment=deployment_config,
            workload=workload_config,
        )
        template = Template.from_stack(stack)

        template.resource_count_is("AWS::SQS::Queue", 2)
        template.has_resource_properties(
            "AWS::SQS::Queue",
            {
                "VisibilityTimeout": 900,
                "RedrivePolicy": Match.object_like({"maxReceiveCount": 3}),
            },
        )
        names = {
            p["Properties"]["Name"]
            for p in template.find_resources("AWS::SSM::Parameter").values()
        }
        assert QUEUE_ARN_SSM in names
        assert f"/{SSM_NAMESPACE}/{QUEUE_NAME}/url" in names
        assert f"/{SSM_NAMESPACE}/{QUEUE_NAME}-dlq/arn" in names

    def test_consumer_trigger_by_ssm_path(self, deployment_config, workload_config):
        template = _lambda_template(
            App(),
            deployment_config,
            workload_config,
            _function(
                "worker",
                triggers=[
                    {
                        "resource_type": "sqs",
                        "queue_ssm_path": QUEUE_ARN_SSM,
                        "batch_size": 1,
                        "max_batching_window_seconds": 0,
                    }
                ],
            ),
        )
        template.resource_count_is("AWS::Lambda::EventSourceMapping", 1)
        template.has_resource_properties(
            "AWS::Lambda::EventSourceMapping", {"BatchSize": 1}
        )

    def test_producer_permission_is_send_only_and_scoped(
        self, deployment_config, workload_config
    ):
        template = _lambda_template(
            App(),
            deployment_config,
            workload_config,
            _function(
                "producer",
                permissions=[{"sqs": "send", "queue_ssm_path": QUEUE_ARN_SSM}],
            ),
        )
        template.resource_count_is("AWS::Lambda::EventSourceMapping", 0)

        sqs_statements = [
            s
            for s in _statements(template)
            if any(a.startswith("sqs:") for a in _actions(s))
        ]
        assert sqs_statements, "producer role has no SQS statement"
        for statement in sqs_statements:
            assert _actions(statement) == ["sqs:SendMessage"]
            resource = statement["Resource"]
            assert resource != "*"
            assert "sqs:ReceiveMessage" not in _actions(statement)
            # A CloudFormation reference to the SSM parameter, not a literal ARN.
            assert QUEUE_ARN_SSM in json.dumps(resource) or "Ref" in json.dumps(
                resource
            )


def _standalone_sqs_template(
    tmp_path, deployment_config, workload_config, dlq: dict
) -> Template:
    (tmp_path / "jobs.json").write_text(
        json.dumps(
            {
                "name": "{{WORKLOAD_NAME}}-{{DEPLOYMENT_NAMESPACE}}-jobs",
                "type": "standard",
                "dead_letter_queue": {
                    "name": "{{WORKLOAD_NAME}}-{{DEPLOYMENT_NAMESPACE}}-jobs-dlq",
                    "max_receive_count": 3,
                    **dlq,
                },
            }
        )
    )
    stack_config = StackConfig(
        stack={"name": "sqs", "module": "sqs_stack", "queue_config_dir": str(tmp_path)},
        workload={"name": "test-workload"},
    )
    stack = SQSStack(App(), "sqs-stack", env=_env())
    stack.build(
        stack_config=stack_config,
        deployment=deployment_config,
        workload=workload_config,
    )
    return Template.from_stack(stack)


class TestDlqAlarmSwitch:
    """The built-in DLQ alarm stays on by default and can be turned off per queue."""

    def test_default_keeps_the_built_in_alarm(
        self, tmp_path, deployment_config, workload_config
    ):
        template = _standalone_sqs_template(
            tmp_path, deployment_config, workload_config, {}
        )
        template.resource_count_is("AWS::CloudWatch::Alarm", 1)
        template.has_resource_properties(
            "AWS::CloudWatch::Alarm",
            {"AlarmName": "test-workload-test-jobs-dlq-messages"},
        )

    @pytest.mark.parametrize("value", [False, "false", "False"])
    def test_alarm_false_skips_it_but_keeps_the_dlq(
        self, tmp_path, deployment_config, workload_config, value
    ):
        template = _standalone_sqs_template(
            tmp_path, deployment_config, workload_config, {"alarm": value}
        )
        template.resource_count_is("AWS::CloudWatch::Alarm", 0)
        template.resource_count_is("AWS::SQS::Queue", 2)
        template.has_resource_properties(
            "AWS::SQS::Queue",
            {"RedrivePolicy": Match.object_like({"maxReceiveCount": 3})},
        )


def _dlq_retention_seconds(template: Template) -> int:
    (dlq,) = [
        q["Properties"]
        for q in template.find_resources("AWS::SQS::Queue").values()
        if q["Properties"]["QueueName"].endswith("-dlq")
    ]
    return dlq["MessageRetentionPeriod"]


class TestDlqRetention:
    """The DLQ's message_retention_period_days is honored; 14 days when not set."""

    def test_configured_value_is_used(
        self, tmp_path, deployment_config, workload_config
    ):
        template = _standalone_sqs_template(
            tmp_path,
            deployment_config,
            workload_config,
            {"message_retention_period_days": 7},
        )
        assert _dlq_retention_seconds(template) == 7 * 86400

    def test_default_is_14_days(self, tmp_path, deployment_config, workload_config):
        template = _standalone_sqs_template(
            tmp_path, deployment_config, workload_config, {}
        )
        assert _dlq_retention_seconds(template) == 14 * 86400
