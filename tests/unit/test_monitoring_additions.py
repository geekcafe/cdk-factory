"""Monitoring stack: alarm widget fix, lambda_duration and DynamoDB presets, SSM widget dimensions."""
import json

import pytest
from test_monitoring_alarm_presets import build


def _alarms(template):
    return template.find_resources("AWS::CloudWatch::Alarm")


def _dashboard_body(template) -> str:
    (dashboard,) = template.find_resources("AWS::CloudWatch::Dashboard").values()
    return json.dumps(dashboard["Properties"]["DashboardBody"])


def _ssm_defaults(template):
    return {p["Default"] for p in template.find_parameters("*").values()}


# --- alarm widget (the `alarms=` TypeError) ------------------------------------


def _alarm_dashboard(alarm_names):
    return {
        "name": "m",
        "alarm_presets": [
            {"type": "sqs_dlq", "name": "dlq-a", "queue_name": "a"},
            {"type": "sqs_dlq", "name": "dlq-b", "queue_name": "b"},
        ],
        "dashboards": [
            {
                "name": "d",
                "widgets": [{"type": "alarm", "title": "Alarms", "alarm_names": alarm_names}],
            }
        ],
    }


def test_alarm_widget_with_one_alarm_synthesizes():
    template = build(_alarm_dashboard(["dlq-a"]))
    body = _dashboard_body(template)
    assert '\\"annotations\\":{\\"alarms\\"' in body
    assert body.count("Fn::GetAtt") == 1


def test_alarm_widget_with_several_alarms_is_a_status_widget():
    template = build(_alarm_dashboard(["dlq-a", "dlq-b"]))
    body = _dashboard_body(template)
    assert '\\"type\\":\\"alarm\\"' in body
    assert body.count("Fn::GetAtt") == 2


def test_alarm_widget_with_no_known_alarm_is_skipped():
    template = build(_alarm_dashboard(["missing"]))
    template.resource_count_is("AWS::CloudWatch::Dashboard", 1)


# --- lambda_duration -------------------------------------------------------------


def test_lambda_duration_preset_defaults():
    template = build(
        {"name": "m", "alarm_presets": [{"type": "lambda_duration", "name": "dur", "function_name": "fn"}]}
    )
    template.has_resource_properties(
        "AWS::CloudWatch::Alarm",
        {
            "Namespace": "AWS/Lambda",
            "MetricName": "Duration",
            "ExtendedStatistic": "p95",
            "Period": 300,
            "Threshold": 3000,
            "Dimensions": [{"Name": "FunctionName", "Value": "fn"}],
            "TreatMissingData": "notBreaching",
        },
    )


def test_lambda_duration_resolves_the_function_name_through_an_ssm_token():
    template = build(
        {
            "name": "m",
            "alarm_presets": [
                {
                    "type": "lambda_duration",
                    "name": "dur",
                    "function_name_ssm": "/app/dev/lambda/publish/name",
                    "statistic": "p99",
                    "threshold": 8000,
                    "period": 60,
                }
            ],
        }
    )
    (alarm,) = _alarms(template).values()
    props = alarm["Properties"]
    assert "Ref" in props["Dimensions"][0]["Value"]
    assert props["ExtendedStatistic"] == "p99"
    assert props["Threshold"] == 8000
    assert props["Period"] == 60
    assert "/app/dev/lambda/publish/name" in _ssm_defaults(template)


def test_lambda_duration_needs_a_function():
    with pytest.raises(ValueError, match="function_name"):
        build({"name": "m", "alarm_presets": [{"type": "lambda_duration", "name": "dur"}]})


# --- DynamoDB presets ------------------------------------------------------------


@pytest.mark.parametrize(
    "preset_type, metric_name",
    [
        ("dynamodb_system_errors", "SystemErrors"),
        ("dynamodb_throttled_requests", "ThrottledRequests"),
    ],
)
def test_dynamodb_preset_is_one_metric_math_alarm_over_table_and_operation(preset_type, metric_name):
    template = build(
        {"name": "m", "alarm_presets": [{"type": preset_type, "name": "ddb", "table_name": "cms"}]}
    )
    (alarm,) = _alarms(template).values()
    props = alarm["Properties"]
    queries = props["Metrics"]
    expression = [q for q in queries if "Expression" in q]
    stats = [q for q in queries if "MetricStat" in q]
    assert len(expression) == 1
    assert expression[0]["Expression"] == "SUM(METRICS())"
    assert expression[0]["ReturnData"] is True
    assert len(stats) == 10
    for query in stats:
        metric = query["MetricStat"]["Metric"]
        assert metric["Namespace"] == "AWS/DynamoDB"
        assert metric["MetricName"] == metric_name
        # Both dimensions are always present: DynamoDB publishes these metrics
        # only on the (TableName, Operation) pair.
        assert {d["Name"] for d in metric["Dimensions"]} == {"TableName", "Operation"}
        assert {"Name": "TableName", "Value": "cms"} in metric["Dimensions"]
        assert query["MetricStat"]["Stat"] == "Sum"
        assert query["ReturnData"] is False
    operations = {
        d["Value"] for q in stats for d in q["MetricStat"]["Metric"]["Dimensions"] if d["Name"] == "Operation"
    }
    assert {"GetItem", "PutItem", "UpdateItem", "DeleteItem", "Query", "Scan"} <= operations
    assert props["Threshold"] == 0
    assert props["ComparisonOperator"] == "GreaterThanThreshold"
    assert props["TreatMissingData"] == "notBreaching"


def test_dynamodb_preset_operations_threshold_and_ssm_table_name():
    template = build(
        {
            "name": "m",
            "sns_topics": [{"name": "alerts"}],
            "alarm_presets": [
                {
                    "type": "dynamodb_throttled_requests",
                    "name": "ddb",
                    "table_name_ssm": "/app/dev/dynamodb/cms/name",
                    "operations": ["GetItem", "Query"],
                    "threshold": 5,
                    "period": 60,
                    "actions": ["alerts"],
                }
            ],
        }
    )
    (alarm,) = _alarms(template).values()
    props = alarm["Properties"]
    stats = [q for q in props["Metrics"] if "MetricStat" in q]
    assert len(stats) == 2
    assert props["Threshold"] == 5
    assert all(q["MetricStat"]["Period"] == 60 for q in stats)
    assert "Ref" in json.dumps(stats[0]["MetricStat"]["Metric"]["Dimensions"])
    assert "/app/dev/dynamodb/cms/name" in _ssm_defaults(template)
    assert len(props["AlarmActions"]) == 1


def test_dynamodb_preset_rejects_more_operations_than_one_alarm_holds():
    operations = [f"Op{index}" for index in range(11)]
    with pytest.raises(ValueError, match="at most 10"):
        build(
            {
                "name": "m",
                "alarm_presets": [
                    {"type": "dynamodb_system_errors", "name": "ddb", "table_name": "t", "operations": operations}
                ],
            }
        )


def test_dynamodb_preset_needs_a_table():
    with pytest.raises(ValueError, match="table_name"):
        build({"name": "m", "alarm_presets": [{"type": "dynamodb_system_errors", "name": "ddb"}]})


def test_dynamodb_alarm_is_deterministic():
    config = {
        "name": "m",
        "alarm_presets": [{"type": "dynamodb_system_errors", "name": "ddb", "table_name": "cms"}],
    }
    assert build(config).to_json() == build(config).to_json()


# --- widget dimensions from SSM --------------------------------------------------


def test_widget_dimensions_can_come_from_ssm_without_a_lookup():
    template = build(
        {
            "name": "m",
            "dashboards": [
                {
                    "name": "d",
                    "widgets": [
                        {
                            "type": "graph",
                            "title": "CloudFront 5xx",
                            "metrics": [
                                {
                                    "namespace": "AWS/CloudFront",
                                    "metric_name": "5xxErrorRate",
                                    "dimensions": {
                                        "DistributionId": "{{ssm:/app/dev/cloudfront/id}}",
                                        "Region": "Global",
                                    },
                                }
                            ],
                        },
                        {
                            "type": "number",
                            "title": "Duration",
                            "metrics": [
                                {
                                    "namespace": "AWS/Lambda",
                                    "metric_name": "Duration",
                                    "dimensions": {"FunctionName": "{{ssm:/app/dev/lambda/publish/name}}"},
                                    "statistic": "p95",
                                }
                            ],
                        },
                    ],
                }
            ],
        }
    )
    body = _dashboard_body(template)
    assert "Ref" in body
    assert "Global" in body
    assert "{{ssm:" not in body
    assert {"/app/dev/cloudfront/id", "/app/dev/lambda/publish/name"} <= _ssm_defaults(template)


def test_widget_literal_dimensions_are_unchanged():
    template = build(
        {
            "name": "m",
            "dashboards": [
                {
                    "name": "d",
                    "widgets": [
                        {
                            "type": "graph",
                            "metrics": [
                                {
                                    "namespace": "AWS/Lambda",
                                    "metric_name": "Errors",
                                    "dimensions": {"FunctionName": "literal-fn"},
                                }
                            ],
                        }
                    ],
                }
            ],
        }
    )
    assert "literal-fn" in _dashboard_body(template)
    assert _ssm_defaults(template) <= {"/cdk-bootstrap/hnb659fds/version"}
