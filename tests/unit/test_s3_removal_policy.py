"""
The bucket ``removal_policy`` values and the CloudFormation policies they produce.
"""

import aws_cdk as cdk
import pytest

from cdk_factory.configurations.resources.s3 import S3BucketConfig


@pytest.mark.parametrize(
    "value,expected",
    [
        (None, cdk.RemovalPolicy.RETAIN),
        ("retain", cdk.RemovalPolicy.RETAIN),
        ("RETAIN", cdk.RemovalPolicy.RETAIN),
        ("destroy", cdk.RemovalPolicy.DESTROY),
        ("snapshot", cdk.RemovalPolicy.SNAPSHOT),
        ("retain_except_on_create", cdk.RemovalPolicy.RETAIN_ON_UPDATE_OR_DELETE),
        ("retain_on_update_or_delete", cdk.RemovalPolicy.RETAIN_ON_UPDATE_OR_DELETE),
    ],
)
def test_removal_policy_values(value, expected):
    config = {"name": "b"} if value is None else {"name": "b", "removal_policy": value}
    assert S3BucketConfig(config).removal_policy == expected
