"""
Lambda permissions: S3 grants scoped to a key prefix, and CloudFront invalidation.

Geek Cafe, LLC
MIT License. See Project Root for the license information.
"""

import pytest
from aws_cdk import App, Stack
from aws_cdk import aws_iam as iam

from cdk_factory.configurations.deployment import DeploymentConfig
from cdk_factory.configurations.resources.lambda_function import LambdaFunctionConfig
from cdk_factory.constructs.lambdas.policies.policy_docs import PolicyDocuments
from cdk_factory.workload.workload_factory import WorkloadConfig

BUCKET = "my-site-bucket"


@pytest.fixture
def policy_docs():
    stack = Stack(App(), "TestStack")
    workload = WorkloadConfig(
        {"workload": {"name": "test-workload", "devops": {"name": "test-devops"}}}
    )
    deployment = DeploymentConfig(
        workload=workload.dictionary,
        deployment={
            "name": "test-deployment",
            "environment": "dev",
            "account": "123456789012",
            "region": "us-east-1",
        },
    )
    role = iam.Role(
        stack, "Role", assumed_by=iam.ServicePrincipal("lambda.amazonaws.com")
    )
    return PolicyDocuments(
        scope=stack,
        role=role,
        lambda_config=LambdaFunctionConfig({"name": "fn", "permissions": []}),
        deployment=deployment,
    )


def _details(policy_docs, permission):
    return policy_docs.get_permission_details(permission)


# ---------- S3 without a prefix: unchanged ----------


def test_read_without_prefix_covers_the_whole_bucket(policy_docs):
    result = _details(policy_docs, {"s3": "read", "bucket": BUCKET})
    assert result["resources"] == [f"arn:aws:s3:::{BUCKET}", f"arn:aws:s3:::{BUCKET}/*"]


def test_write_without_prefix_covers_the_whole_bucket(policy_docs):
    result = _details(policy_docs, {"s3": "write", "bucket": BUCKET})
    assert result["resources"] == [f"arn:aws:s3:::{BUCKET}", f"arn:aws:s3:::{BUCKET}/*"]
    assert "s3:PutObject" in result["actions"]


def test_delete_without_prefix_is_still_png_only(policy_docs):
    result = _details(policy_docs, {"s3": "delete", "bucket": BUCKET})
    assert result["resources"] == [f"arn:aws:s3:::{BUCKET}/*.png"]
    assert "png" in result["description"]


# ---------- S3 with a prefix ----------


def test_read_with_prefix(policy_docs):
    result = _details(policy_docs, {"s3": "read", "bucket": BUCKET, "prefix": "public/"})
    assert result["resources"] == [
        f"arn:aws:s3:::{BUCKET}",  # listing is a bucket-level action
        f"arn:aws:s3:::{BUCKET}/public/*",
    ]
    assert result["actions"] == ["s3:GetObject", "s3:ListBucket"]


def test_write_with_prefix(policy_docs):
    result = _details(policy_docs, {"s3": "write", "bucket": BUCKET, "prefix": "uploads/"})
    assert f"arn:aws:s3:::{BUCKET}/uploads/*" in result["resources"]
    assert f"arn:aws:s3:::{BUCKET}/*" not in result["resources"]


def test_delete_with_prefix_covers_every_file_type_under_it(policy_docs):
    result = _details(policy_docs, {"s3": "delete", "bucket": BUCKET, "prefix": "public/"})
    assert result["resources"] == [f"arn:aws:s3:::{BUCKET}/public/*"]
    assert result["actions"] == ["s3:DeleteObject", "s3:GetBucketLocation"]
    assert "png" not in result["description"]


def test_several_prefixes(policy_docs):
    result = _details(
        policy_docs,
        {"s3": "delete", "bucket": BUCKET, "prefix": ["public/", "uploads/"]},
    )
    assert result["resources"] == [
        f"arn:aws:s3:::{BUCKET}/public/*",
        f"arn:aws:s3:::{BUCKET}/uploads/*",
    ]


def test_nag_suppression_matches_the_resources(policy_docs):
    result = _details(policy_docs, {"s3": "write", "bucket": BUCKET, "prefix": "uploads/"})
    assert result["nag"]["resources"] == [f"Resource::{r}" for r in result["resources"]]


def test_sids_differ_between_scoped_and_unscoped_grants_on_one_bucket(policy_docs):
    sids = {
        _details(policy_docs, {"s3": "write", "bucket": BUCKET})["sid"],
        _details(policy_docs, {"s3": "write", "bucket": BUCKET, "prefix": "public/"})["sid"],
        _details(policy_docs, {"s3": "write", "bucket": BUCKET, "prefix": "uploads/"})["sid"],
    }
    assert len(sids) == 3
    for sid in sids:
        assert sid.isalnum() and len(sid) <= 64


@pytest.mark.parametrize("prefix", ["/public/", "public/*", "*", ["ok/", "/bad"], [""], [5]])
def test_invalid_prefixes_are_rejected(policy_docs, prefix):
    with pytest.raises(ValueError):
        _details(policy_docs, {"s3": "read", "bucket": BUCKET, "prefix": prefix})


@pytest.mark.parametrize("empty", [None, "", []])
def test_an_empty_prefix_means_no_prefix(policy_docs, empty):
    result = _details(policy_docs, {"s3": "read", "bucket": BUCKET, "prefix": empty})
    assert result["resources"][-1] == f"arn:aws:s3:::{BUCKET}/*"


# ---------- CloudFront ----------


def test_invalidate_any_distribution_in_the_account(policy_docs):
    result = _details(policy_docs, {"cloudfront": "invalidate"})
    assert result["actions"] == ["cloudfront:CreateInvalidation"]
    assert result["resources"] == ["arn:aws:cloudfront::123456789012:distribution/*"]
    assert result["name"] == "CloudFront"


def test_invalidate_one_distribution(policy_docs):
    result = _details(policy_docs, {"cloudfront": "invalidate", "distribution": "E123ABC"})
    assert result["resources"] == ["arn:aws:cloudfront::123456789012:distribution/E123ABC"]
    assert result["sid"] != _details(policy_docs, {"cloudfront": "invalidate"})["sid"]


def test_unknown_cloudfront_action(policy_docs):
    with pytest.raises(ValueError):
        _details(policy_docs, {"cloudfront": "delete"})
