"""Monitoring stack: alarm presets, SSM references, topic email from env."""
import aws_cdk as cdk
import pytest
from aws_cdk import App
from aws_cdk.assertions import Match, Template

from cdk_factory.configurations.deployment import DeploymentConfig
from cdk_factory.configurations.stack import StackConfig
from cdk_factory.stack_library.monitoring.monitoring_stack import MonitoringStack
from cdk_factory.workload.workload_factory import WorkloadConfig


def build(monitoring, region="us-east-1"):
    workload = WorkloadConfig({"workload": {"name": "w", "devops": {"name": "d"}}})
    deployment = DeploymentConfig(
        workload=workload.dictionary,
        deployment={"name": "d", "environment": "dev", "account": "123456789012", "region": region},
    )
    stack_config = StackConfig({"monitoring": monitoring}, workload=workload.dictionary)
    stack = MonitoringStack(
        App(), "M", stack_config=stack_config, deployment=deployment,
        env=cdk.Environment(account="123456789012", region=region),
    )
    stack.build()
    return Template.from_stack(stack)


def test_presets_create_alarms_wired_to_the_topic(monkeypatch):
    monkeypatch.setenv("ALARM_EMAIL", "ops@example.com")
    template = build(
        {
            "name": "m",
            "sns_topics": [{"name": "alerts", "email_from_env": "ALARM_EMAIL"}],
            "alarm_presets": [
                {"type": "sqs_dlq", "name": "dlq", "queue_name": "site-deletion-dlq", "actions": ["alerts"]},
                {"type": "lambda_errors", "name": "fn", "function_name": "publish", "actions": ["alerts"]},
                {"type": "api_5xx", "name": "api", "api_name": "cms", "stage": "prod", "actions": ["alerts"]},
                {"type": "cloudfront_5xx", "name": "cf", "distribution_id": "E123", "actions": ["alerts"]},
            ],
        }
    )
    template.resource_count_is("AWS::CloudWatch::Alarm", 4)
    template.has_resource_properties(
        "AWS::CloudWatch::Alarm",
        {
            "Namespace": "AWS/SQS",
            "MetricName": "ApproximateNumberOfMessagesVisible",
            "Threshold": 0,
            "ComparisonOperator": "GreaterThanThreshold",
            "Dimensions": [{"Name": "QueueName", "Value": "site-deletion-dlq"}],
            "AlarmActions": [Match.any_value()],
        },
    )
    template.has_resource_properties("AWS::CloudWatch::Alarm", {"Namespace": "AWS/Lambda", "MetricName": "Errors"})
    template.has_resource_properties("AWS::CloudWatch::Alarm", {"Namespace": "AWS/ApiGateway", "MetricName": "5XXError"})
    template.has_resource_properties("AWS::CloudWatch::Alarm", {"Namespace": "AWS/CloudFront", "MetricName": "5xxErrorRate", "Threshold": 5})
    template.has_resource_properties(
        "AWS::SNS::Subscription", {"Protocol": "email", "Endpoint": "ops@example.com"}
    )


def test_no_email_subscription_when_env_unset(monkeypatch):
    monkeypatch.delenv("ALARM_EMAIL", raising=False)
    template = build({"name": "m", "sns_topics": [{"name": "alerts", "email_from_env": "ALARM_EMAIL"}]})
    template.resource_count_is("AWS::SNS::Subscription", 0)


def test_ssm_references_are_dynamic_and_existing_topic_is_an_action():
    template = build(
        {
            "name": "m",
            "alarm_presets": [
                {
                    "type": "sqs_dlq",
                    "name": "dlq",
                    "queue_name_ssm": "/app/dev/sqs/dlq/name",
                    "actions": [{"ssm": "/app/dev/sns/alerts/arn"}],
                }
            ],
        }
    )
    (alarm,) = template.find_resources("AWS::CloudWatch::Alarm").values()
    props = alarm["Properties"]
    param = props["Dimensions"][0]["Value"]
    assert param == {"Ref": Match.any_value()} or "Ref" in param
    assert len(props["AlarmActions"]) == 1
    params = template.find_parameters("*")
    assert any(p["Default"] == "/app/dev/sqs/dlq/name" for p in params.values())
    assert any(p["Default"] == "/app/dev/sns/alerts/arn" for p in params.values())


def test_unknown_preset_type_and_missing_target_raise():
    with pytest.raises(ValueError, match="Unsupported"):
        build({"name": "m", "alarm_presets": [{"type": "nope", "name": "x"}]})
    with pytest.raises(ValueError, match="queue_name"):
        build({"name": "m", "alarm_presets": [{"type": "sqs_dlq", "name": "x"}]})


def test_the_stack_factory_can_load_and_build_it():
    """The factory creates a module with scope and id only, then calls build(stack_config=...)."""
    from cdk_factory.stack.stack_factory import StackFactory

    workload = WorkloadConfig({"workload": {"name": "w", "devops": {"name": "d"}}})
    deployment = DeploymentConfig(
        workload=workload.dictionary,
        deployment={"name": "d", "environment": "dev", "account": "123456789012", "region": "us-east-1"},
    )
    stack_config = StackConfig(
        {
            "name": "m",
            "module": "monitoring_library_module",
            "monitoring": {
                "name": "m",
                "alarm_presets": [{"type": "sqs_dlq", "name": "dlq", "queue_name": "q-dlq"}],
            },
        },
        workload=workload.dictionary,
    )
    module = StackFactory().load_module(
        module_name="monitoring_library_module",
        scope=App(),
        id="m",
        deployment=deployment,
        stack_config=stack_config,
    )
    module.build(stack_config=stack_config, deployment=deployment, workload=workload)
    Template.from_stack(module).resource_count_is("AWS::CloudWatch::Alarm", 1)


def test_cloudfront_alarm_outside_us_east_1_fails_synth():
    config = {
        "name": "m",
        "alarm_presets": [{"type": "cloudfront_5xx", "name": "cf", "distribution_id": "E123"}],
    }
    with pytest.raises(ValueError, match="us-east-1"):
        build(config, region="eu-west-1")


def test_non_cloudfront_alarm_outside_us_east_1_is_allowed():
    config = {
        "name": "m",
        "alarm_presets": [{"type": "sqs_dlq", "name": "dlq", "queue_name": "q"}],
    }
    build(config, region="eu-west-1").resource_count_is("AWS::CloudWatch::Alarm", 1)
