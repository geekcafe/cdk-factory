"""
CloudFrontDistributionConstruct: serve a bucket from a configured folder
(`cloudfront.origin_path`), for example "public".

Geek Cafe, LLC
MIT License. See Project Root for the license information.
"""

import aws_cdk as cdk
import pytest
from aws_cdk import App, Stack
from aws_cdk import aws_s3 as s3
from aws_cdk.assertions import Match, Template

from cdk_factory.configurations.stack import StackConfig
from cdk_factory.constructs.cloudfront.cloudfront_distribution_construct import (
    CloudFrontDistributionConstruct,
)


def _template(cloudfront_config=None, sub_directory=None):
    stack = Stack(
        App(),
        "OriginPathStack",
        env=cdk.Environment(account="123456789012", region="us-east-1"),
    )
    bucket = s3.Bucket(stack, "CdnBucket")
    stack_config = StackConfig(
        {"name": "cdn", "cloudfront": cloudfront_config or {}},
        workload={"workload": {"name": "test", "devops": {"name": "test"}}},
    )
    CloudFrontDistributionConstruct(
        stack,
        "CDN",
        source_bucket=bucket,
        aliases=None,
        source_bucket_sub_directory=sub_directory,
        restrict_to_known_hosts=False,
        stack_config=stack_config,
    )
    return Template.from_stack(stack)


def _origin_paths(template):
    distributions = template.find_resources("AWS::CloudFront::Distribution")
    origins = [
        origin
        for resource in distributions.values()
        for origin in resource["Properties"]["DistributionConfig"]["Origins"]
    ]
    return [origin.get("OriginPath") for origin in origins]


def test_origin_path_from_config():
    assert _origin_paths(_template({"origin_path": "public"})) == ["/public"]


@pytest.mark.parametrize("value", ["/public", "public/", "/public/"])
def test_slashes_are_normalized(value):
    assert _origin_paths(_template({"origin_path": value})) == ["/public"]


def test_nested_origin_path():
    assert _origin_paths(_template({"origin_path": "sites/main"})) == ["/sites/main"]


def test_no_origin_path_serves_the_bucket_root():
    assert _origin_paths(_template({})) == [None]


def test_versioned_assets_still_set_the_origin_path():
    assert _origin_paths(_template({}, sub_directory="1.2.3")) == ["/1.2.3"]


def test_origin_path_cannot_be_combined_with_versioned_assets():
    with pytest.raises(ValueError, match="origin_path"):
        _template({"origin_path": "public"}, sub_directory="1.2.3")


def test_the_bucket_policy_still_grants_the_distribution_read_access():
    template = _template({"origin_path": "public"})
    template.has_resource_properties(
        "AWS::S3::BucketPolicy",
        {
            "PolicyDocument": Match.object_like(
                {
                    "Statement": Match.array_with(
                        [
                            Match.object_like(
                                {
                                    "Action": ["s3:GetObject", "s3:ListBucket"],
                                    "Principal": {
                                        "Service": "cloudfront.amazonaws.com"
                                    },
                                }
                            )
                        ]
                    )
                }
            )
        },
    )
