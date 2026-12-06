"""
S3BucketConstruct applies bucket.lifecycle_rules.

The setting was documented and parsed, but never passed to the bucket, so
lifecycle rules in a stack config were silently ignored.

Geek Cafe, LLC
MIT License. See Project Root for the license information.
"""

import pytest
from aws_cdk import App, Stack
from aws_cdk.assertions import Match, Template

from cdk_factory.configurations.deployment import DeploymentConfig
from cdk_factory.configurations.stack import StackConfig
from cdk_factory.constructs.s3_buckets.s3_bucket_construct import S3BucketConstruct
from cdk_factory.workload.workload_factory import WorkloadConfig


def _template(bucket_config):
    stack = Stack(App(), "LifecycleStack")
    workload = WorkloadConfig(
        {"workload": {"name": "test", "devops": {"name": "test"}}}
    )
    deployment = DeploymentConfig(
        workload=workload.dictionary,
        deployment={
            "name": "deployment",
            "environment": "dev",
            "account": "123456789012",
            "region": "us-east-1",
        },
    )
    stack_config = StackConfig(
        {"name": "bucket", "bucket": {"name": "lifecycle-bucket", **bucket_config}},
        workload=workload.dictionary,
    )
    S3BucketConstruct(stack, "Bucket", stack_config=stack_config, deployment=deployment)
    return Template.from_stack(stack)


def _rules(template):
    buckets = template.find_resources("AWS::S3::Bucket")
    (bucket,) = buckets.values()
    return bucket["Properties"].get("LifecycleConfiguration", {}).get("Rules", [])


def test_no_rules_by_default():
    assert _rules(_template({})) == []


def test_expiration_rule_with_a_prefix():
    rules = _rules(_template({"lifecycle_rules": [{"expiration_days": 90, "prefix": "tmp/"}]}))
    assert len(rules) == 1
    assert rules[0]["ExpirationInDays"] == 90
    assert rules[0]["Prefix"] == "tmp/"
    assert rules[0]["Status"] == "Enabled"
    assert rules[0]["Id"] == "rule-1"


def test_rule_without_a_prefix_covers_the_bucket():
    rules = _rules(_template({"lifecycle_rules": [{"expiration_days": 7}]}))
    assert "Prefix" not in rules[0]


def test_several_rules_and_all_actions():
    rules = _rules(
        _template(
            {
                "lifecycle_rules": [
                    {"id": "uploads", "prefix": "uploads/", "expiration_days": 1},
                    {
                        "id": "cleanup",
                        "noncurrent_version_expiration_days": 30,
                        "abort_incomplete_multipart_upload_days": 2,
                        "enabled": False,
                    },
                ]
            }
        )
    )
    by_id = {r["Id"]: r for r in rules}
    assert by_id["uploads"]["ExpirationInDays"] == 1
    assert by_id["cleanup"]["NoncurrentVersionExpiration"]["NoncurrentDays"] == 30
    assert by_id["cleanup"]["AbortIncompleteMultipartUpload"]["DaysAfterInitiation"] == 2
    assert by_id["cleanup"]["Status"] == "Disabled"


@pytest.mark.parametrize(
    "rule",
    [
        {"prefix": "tmp/"},
        {},
        {"expiration_days": 0},
        {"expiration_days": -1},
        {"expiration_days": "7"},
        {"expiration_days": 1.5},
        {"expiration_days": True},
        "not a rule",
    ],
)
def test_invalid_rules_fail_loudly(rule):
    with pytest.raises(ValueError, match="lifecycle_rules"):
        _template({"lifecycle_rules": [rule]})
