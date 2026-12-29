"""
MultiTenantSiteHostingStack: shared bucket, multi-tenant distribution, wildcard
certificate and DNS record.

Geek Cafe, LLC
MIT License. See Project Root for the license information.
"""

import copy
import json

import aws_cdk as cdk
import pytest
from aws_cdk import App
from aws_cdk.assertions import Match, Template

from cdk_factory.configurations.deployment import DeploymentConfig
from cdk_factory.configurations.stack import StackConfig
from cdk_factory.stack_library.websites.multi_tenant_site_hosting_stack import (
    MultiTenantSiteHostingStack,
)
from cdk_factory.workload.workload_factory import WorkloadConfig

CONFIG = {
    "name": "test-dev-sites-hosting",
    "module": "multi_tenant_site_hosting",
    "bucket": {
        "name": "test-dev-sites",
        "removal_policy": "retain_except_on_create",
        "cors_rules": [
            {
                "allowed_methods": ["PUT"],
                "allowed_origins": ["https://admin.example.com"],
                "allowed_headers": ["*"],
            }
        ],
        "lifecycle_rules": [
            {"id": "uploads", "prefix": "uploads/", "expiration_days": 1},
            {"id": "preview", "prefix": "_preview/", "expiration_days": 8},
        ],
    },
    "sites_domain": "sites.dev.example.com",
    "dns": {"hosted_zone_id": "Z123EXAMPLE", "hosted_zone_name": "dev.example.com"},
    "distribution": {
        "comment": "Shared sites",
        "tenant_parameter": "siteId",
        "default_root_object": "index.html",
        "enable_url_rewrite": True,
        "response_headers_policy": "SecurityHeaders",
        "redirect_store": True,
    },
    "ssm": {
        "exports": {
            "distribution_id": "/test/dev/sites-hosting/distribution-id",
            "connection_group_id": "/test/dev/sites-hosting/connection-group-id",
            "routing_endpoint": "/test/dev/sites-hosting/routing-endpoint",
            "sites_domain": "/test/dev/sites-hosting/sites-domain",
            "bucket_name": "/test/dev/sites-hosting/bucket-name",
            "redirect_store_arn": "/test/dev/sites-hosting/redirect-store-arn",
        }
    },
}


def build(tmp_path, config=None, region="us-east-1"):
    config = copy.deepcopy(CONFIG if config is None else config)
    app = App(outdir=str(tmp_path / "cdk.out"))
    workload = WorkloadConfig(
        {
            "workload": {
                "name": "test",
                "devops": {"name": "test"},
                "paths": [str(tmp_path)],
            }
        }
    )
    workload.paths = [str(tmp_path)]
    deployment = DeploymentConfig(
        workload=workload.dictionary, deployment={"name": "dev", "environment": "dev"}
    )
    stack_config = StackConfig(config, workload=workload.dictionary)
    stack = MultiTenantSiteHostingStack(
        app, "SitesHosting", env=cdk.Environment(account="123456789012", region=region)
    )
    stack.build(stack_config=stack_config, deployment=deployment, workload=workload)
    app.synth()
    return Template.from_stack(stack)


@pytest.fixture
def template(tmp_path):
    return build(tmp_path)


def _distribution(template):
    (resource,) = template.find_resources("AWS::CloudFront::Distribution").values()
    return resource["Properties"]["DistributionConfig"]


def test_distribution_is_multi_tenant_with_site_parameter(template):
    config = _distribution(template)
    assert config["ConnectionMode"] == "tenant-only"
    (parameter,) = config["TenantConfig"]["ParameterDefinitions"]
    assert parameter["Name"] == "siteId"
    assert parameter["Definition"]["StringSchema"]["Required"] is True
    (origin,) = config["Origins"]
    assert origin["OriginPath"] == "/sites/{{siteId}}/public"
    assert config["DefaultRootObject"] == "index.html"
    assert config["DefaultCacheBehavior"]["ViewerProtocolPolicy"] == "redirect-to-https"
    assert config["ViewerCertificate"]["SslSupportMethod"] == "sni-only"


def test_distribution_has_no_settings_cloudfront_refuses_for_multi_tenant(template):
    """CloudFront answers 400 InvalidRequest for these on a multi-tenant distribution."""
    config = _distribution(template)
    refused = {
        "IPV6Enabled",
        "Aliases",
        "PriceClass",
        "AnycastIpListId",
        "ContinuousDeploymentPolicyId",
        "Staging",
        "CNAMEs",
    }
    assert refused.isdisjoint(config), refused & set(config)
    behaviors = [config["DefaultCacheBehavior"], *config.get("CacheBehaviors", [])]
    for behavior in behaviors:
        assert {
            "ForwardedValues",
            "SmoothStreaming",
            "TrustedSigners",
            "DefaultTTL",
            "MaxTTL",
            "MinTTL",
        }.isdisjoint(behavior)


def test_ipv6_is_set_on_the_connection_group(template):
    (group,) = template.find_resources("AWS::CloudFront::ConnectionGroup").values()
    assert group["Properties"]["Ipv6Enabled"] is True


def test_no_tenants_are_created(template):
    template.resource_count_is("AWS::CloudFront::DistributionTenant", 0)


def test_one_connection_group(template):
    template.resource_count_is("AWS::CloudFront::ConnectionGroup", 1)


def test_wildcard_certificate(template):
    template.has_resource_properties(
        "AWS::CertificateManager::Certificate",
        {"DomainName": "*.sites.dev.example.com", "ValidationMethod": "DNS"},
    )


def test_wildcard_record_points_at_routing_endpoint(template):
    template.has_resource_properties(
        "AWS::Route53::RecordSet",
        {
            "Name": "*.sites.dev.example.com.",
            "Type": "CNAME",
            "HostedZoneId": "Z123EXAMPLE",
            "ResourceRecords": [
                {
                    "Fn::GetAtt": [
                        Match.string_like_regexp("SitesConnectionGroup"),
                        "RoutingEndpoint",
                    ]
                }
            ],
        },
    )


def test_bucket_is_private_and_uses_config(template):
    template.resource_count_is("AWS::S3::Bucket", 1)
    (bucket,) = template.find_resources("AWS::S3::Bucket").values()
    props = bucket["Properties"]
    assert props["PublicAccessBlockConfiguration"]["BlockPublicAcls"] is True
    assert props["CorsConfiguration"]["CorsRules"][0]["AllowedMethods"] == ["PUT"]
    rules = {r["Id"]: r for r in props["LifecycleConfiguration"]["Rules"]}
    assert rules["uploads"]["Prefix"] == "uploads/"
    assert rules["uploads"]["ExpirationInDays"] == 1
    assert rules["preview"]["Prefix"] == "_preview/"
    assert rules["preview"]["ExpirationInDays"] == 8
    # Kept on update and stack delete; removed only when the first create rolls back.
    assert bucket["DeletionPolicy"] == "RetainExceptOnCreate"
    assert bucket["UpdateReplacePolicy"] == "Retain"


def test_origin_access_control(template):
    template.has_resource_properties(
        "AWS::CloudFront::OriginAccessControl",
        {
            "OriginAccessControlConfig": Match.object_like(
                {
                    "OriginAccessControlOriginType": "s3",
                    "SigningBehavior": "always",
                    "SigningProtocol": "sigv4",
                }
            )
        },
    )
    (origin,) = _distribution(template)["Origins"]
    assert "Fn::GetAtt" in origin["OriginAccessControlId"]


def test_bucket_policy_reads_only_sites_folder_for_this_distribution(template):
    policies = list(template.find_resources("AWS::S3::BucketPolicy").values())
    statements = [
        s
        for p in policies
        for s in p["Properties"]["PolicyDocument"]["Statement"]
        if s.get("Principal") == {"Service": "cloudfront.amazonaws.com"}
    ]
    (statement,) = statements
    assert statement["Action"] == "s3:GetObject"
    assert json.dumps(statement["Resource"]).count("/sites/*") == 1
    source_arn = json.dumps(statement["Condition"]["StringEquals"]["AWS:SourceArn"])
    assert "distribution" in source_arn
    assert "SitesDistribution" in source_arn
    assert "distribution/*" not in source_arn


def test_function_and_key_value_store(template):
    template.resource_count_is("AWS::CloudFront::KeyValueStore", 1)
    template.has_resource_properties(
        "AWS::CloudFront::Function",
        {
            "FunctionConfig": Match.object_like(
                {
                    "Runtime": "cloudfront-js-2.0",
                    "KeyValueStoreAssociations": Match.any_value(),
                }
            ),
            "FunctionCode": Match.string_like_regexp("kvs.get"),
        },
    )
    (association,) = _distribution(template)["DefaultCacheBehavior"][
        "FunctionAssociations"
    ]
    assert association["EventType"] == "viewer-request"


def test_no_store_when_redirect_store_is_false(tmp_path):
    config = copy.deepcopy(CONFIG)
    config["distribution"]["redirect_store"] = False
    del config["ssm"]["exports"]["redirect_store_arn"]
    template = build(tmp_path, config)
    template.resource_count_is("AWS::CloudFront::KeyValueStore", 0)
    template.resource_count_is("AWS::CloudFront::Function", 1)


def test_no_function_when_nothing_to_do(tmp_path):
    config = copy.deepcopy(CONFIG)
    config["distribution"]["redirect_store"] = False
    config["distribution"]["enable_url_rewrite"] = False
    del config["ssm"]["exports"]["redirect_store_arn"]
    template = build(tmp_path, config)
    template.resource_count_is("AWS::CloudFront::Function", 0)
    assert "FunctionAssociations" not in _distribution(template)["DefaultCacheBehavior"]


def test_security_headers_policy_is_attached(template):
    assert _distribution(template)["DefaultCacheBehavior"]["ResponseHeadersPolicyId"]


def test_ssm_exports(template):
    names = {
        p["Properties"]["Name"]
        for p in template.find_resources("AWS::SSM::Parameter").values()
    }
    assert names == set(CONFIG["ssm"]["exports"].values())


def test_unknown_export_key_is_rejected(tmp_path):
    config = copy.deepcopy(CONFIG)
    config["ssm"]["exports"]["nope"] = "/x"
    with pytest.raises(ValueError, match="nope"):
        build(tmp_path, config)


def test_redirect_store_export_needs_the_store(tmp_path):
    config = copy.deepcopy(CONFIG)
    config["distribution"]["redirect_store"] = False
    with pytest.raises(ValueError, match="redirect_store"):
        build(tmp_path, config)


@pytest.mark.parametrize(
    "path, key",
    [
        (("sites_domain",), "sites_domain"),
        (("dns", "hosted_zone_id"), "dns.hosted_zone_id"),
        (("dns", "hosted_zone_name"), "dns.hosted_zone_name"),
    ],
)
def test_missing_required_values_raise(tmp_path, path, key):
    config = copy.deepcopy(CONFIG)
    target = config
    for part in path[:-1]:
        target = target[part]
    del target[path[-1]]
    with pytest.raises(ValueError, match=key):
        build(tmp_path, config)


def test_other_region_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="us-east-1"):
        build(tmp_path, region="eu-west-1")


def test_unsupported_response_headers_policy_is_rejected(tmp_path):
    config = copy.deepcopy(CONFIG)
    config["distribution"]["response_headers_policy"] = "Other"
    with pytest.raises(ValueError, match="response_headers_policy"):
        build(tmp_path, config)


def test_same_config_gives_same_template(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    first = build(tmp_path / "a").to_json()
    second = build(tmp_path / "b").to_json()
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def test_no_custom_error_responses_by_default(template):
    assert "CustomErrorResponses" not in _distribution(template)


def test_custom_error_responses_map_403_and_404_to_the_404_page(tmp_path):
    config = copy.deepcopy(CONFIG)
    config["distribution"]["custom_error_responses"] = {"error_caching_min_ttl": 30}
    responses = _distribution(build(tmp_path, config))["CustomErrorResponses"]
    assert sorted(r["ErrorCode"] for r in responses) == [403, 404]
    for response in responses:
        assert response["ResponseCode"] == 404
        assert response["ResponsePagePath"] == "/404.html"
        assert response["ErrorCachingMinTTL"] == 30


def test_custom_error_page_path_must_be_absolute(tmp_path):
    config = copy.deepcopy(CONFIG)
    config["distribution"]["custom_error_responses"] = {"page_path": "404.html"}
    with pytest.raises(ValueError, match="page_path"):
        build(tmp_path, config)


# --- path redirects (opt-in) -------------------------------------------------

import pathlib
import shutil
import subprocess

PATH_CONFIG = copy.deepcopy(CONFIG)
PATH_CONFIG["distribution"]["path_redirects"] = True


def _function_code(template) -> str:
    (resource,) = template.find_resources("AWS::CloudFront::Function").values()
    return resource["Properties"]["FunctionCode"]


def test_function_code_is_unchanged_when_path_redirects_is_off(template):
    golden = (
        pathlib.Path(__file__).parent / "data" / "multi_tenant_viewer_request_1_23_0.js"
    ).read_text()
    assert _function_code(template) == golden
    assert "p|" not in _function_code(template)


def test_path_redirects_adds_the_path_lookup(tmp_path):
    code = _function_code(build(tmp_path, PATH_CONFIG))
    assert "'p|' + host + reqPath" in code
    assert len(code.encode()) < 10_000


def test_path_redirects_without_the_store_is_rejected(tmp_path):
    config = copy.deepcopy(PATH_CONFIG)
    config["distribution"]["redirect_store"] = False
    del config["ssm"]["exports"]["redirect_store_arn"]
    with pytest.raises(ValueError, match="path_redirects.*redirect_store"):
        build(tmp_path, config)


HARNESS = """
const cf = {{ kvs: () => ({{ get: async (k) => {{
  const d = {store};
  if (!(k in d)) throw new Error('KeyNotFound');
  if (d[k] === '__throw__') throw new Error('boom');
  return d[k];
}} }}) }};
{code}
const event = {event};
const out = await handler(event);
console.log(JSON.stringify(out));
"""


def _run(code: str, store: dict, host: str, uri: str, qs=None):
    body = code.replace("import cf from 'cloudfront';\n", "")
    script = HARNESS.format(
        store=json.dumps(store),
        code=body,
        event=json.dumps(
            {
                "request": {
                    "uri": uri,
                    "headers": {"host": {"value": host}},
                    "querystring": qs or {},
                }
            }
        ),
    )
    path = pathlib.Path(__import__("tempfile").mkdtemp()) / "run.mjs"
    path.write_text(script)
    result = subprocess.run(
        ["node", str(path)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


@pytest.fixture
def path_code(tmp_path):
    return _function_code(build(tmp_path, PATH_CONFIG))


@needs_node
def test_hit_301_relative_keeps_query(path_code):
    out = _run(path_code, {"p|a.com/old": "301|/new"}, "a.com", "/old", {"x": {"value": "1"}})
    assert out["statusCode"] == 301
    assert out["headers"]["location"]["value"] == "/new?x=1"


@needs_node
def test_hit_302_absolute(path_code):
    out = _run(path_code, {"p|a.com/old": "302|https://other.example/x"}, "a.com", "/old")
    assert out["statusCode"] == 302
    assert out["headers"]["location"]["value"] == "https://other.example/x"


@needs_node
def test_target_with_own_query_does_not_get_another(path_code):
    out = _run(path_code, {"p|a.com/old": "308|/new?a=b"}, "a.com", "/old", {"x": {"value": "1"}})
    assert out["statusCode"] == 308
    assert out["headers"]["location"]["value"] == "/new?a=b"


@needs_node
def test_host_redirect_wins(path_code):
    store = {"b.com": "a.com", "p|b.com/old": "301|/new"}
    out = _run(path_code, store, "b.com", "/old")
    assert out["headers"]["location"]["value"] == "https://a.com/old"


@needs_node
def test_miss_serves_the_request_with_clean_url_rewrite(path_code):
    out = _run(path_code, {}, "a.com", "/about")
    assert out["uri"] == "/about/index.html"


@needs_node
def test_media_and_long_paths_never_look_up(path_code):
    store = {"p|a.com/media/x.png": "301|/n", "p|a.com/" + "a" * 299: "301|/n"}
    assert _run(path_code, store, "a.com", "/media/x.png")["uri"] == "/media/x.png"
    long_uri = "/" + "a" * 299
    assert "statusCode" not in _run(path_code, store, "a.com", long_uri)


@needs_node
@pytest.mark.parametrize(
    "value",
    ["abc", "301|javascript:alert(1)", "301|//evil.com", "301|", "301|/\\evil.com",
     "200|/x", "|/x", "301|http://insecure.example", "__throw__"],
)
def test_bad_values_are_served_normally(path_code, value):
    out = _run(path_code, {"p|a.com/old": value}, "a.com", "/old")
    assert "statusCode" not in out
    assert out["uri"] == "/old/index.html"


# --- custom response headers policy -------------------------------------------

CUSTOM_POLICY = {
    "name": "sites-headers",
    "security_headers": {
        "strict_transport_security": {
            "max_age_seconds": 31536000,
            "include_subdomains": True,
        },
        "frame_options": {"value": "SAMEORIGIN"},
        "content_type_options": {},
        "referrer_policy": {"value": "strict-origin-when-cross-origin"},
        "content_security_policy": {
            "value": "default-src 'self'; report-uri /csp/report",
            "report_only": True,
        },
    },
}


def _with_policy(policy):
    config = copy.deepcopy(CONFIG)
    config["distribution"]["response_headers_policy"] = policy
    return config


def test_default_policy_is_still_the_managed_one_and_no_custom_policy_is_created(template):
    template.resource_count_is("AWS::CloudFront::ResponseHeadersPolicy", 0)
    assert _distribution(template)["DefaultCacheBehavior"]["ResponseHeadersPolicyId"]


def test_custom_policy_sends_report_only_csp(tmp_path):
    template = build(tmp_path, _with_policy(CUSTOM_POLICY))
    template.has_resource_properties(
        "AWS::CloudFront::ResponseHeadersPolicy",
        {
            "ResponseHeadersPolicyConfig": {
                "Name": "sites-headers",
                "SecurityHeadersConfig": {
                    "StrictTransportSecurity": Match.object_like(
                        {"AccessControlMaxAgeSec": 31536000, "IncludeSubdomains": True}
                    ),
                    "FrameOptions": Match.object_like({"FrameOption": "SAMEORIGIN"}),
                },
                "CustomHeadersConfig": {
                    "Items": [
                        {
                            "Header": "Content-Security-Policy-Report-Only",
                            "Value": "default-src 'self'; report-uri /csp/report",
                            "Override": True,
                        }
                    ]
                },
            }
        },
    )
    # The behavior references the created policy, not the managed one.
    policy_id = _distribution(template)["DefaultCacheBehavior"]["ResponseHeadersPolicyId"]
    assert "Ref" in policy_id


def test_custom_policy_can_send_enforced_and_report_only_csp_together(tmp_path):
    policy = copy.deepcopy(CUSTOM_POLICY)
    policy["security_headers"]["content_security_policy"] = {
        "value": "frame-ancestors 'none'"
    }
    policy["custom_headers"] = [
        {"header": "Content-Security-Policy-Report-Only", "value": "default-src 'self'"}
    ]
    template = build(tmp_path, _with_policy(policy))
    template.has_resource_properties(
        "AWS::CloudFront::ResponseHeadersPolicy",
        {
            "ResponseHeadersPolicyConfig": {
                "SecurityHeadersConfig": Match.object_like(
                    {
                        "ContentSecurityPolicy": {
                            "ContentSecurityPolicy": "frame-ancestors 'none'",
                            "Override": True,
                        }
                    }
                ),
                "CustomHeadersConfig": {
                    "Items": [
                        Match.object_like(
                            {"Header": "Content-Security-Policy-Report-Only"}
                        )
                    ]
                },
                "Name": Match.any_value(),
            }
        },
    )


def test_custom_policy_without_a_name_gets_a_generated_one(tmp_path):
    policy = copy.deepcopy(CUSTOM_POLICY)
    del policy["name"]
    template = build(tmp_path, _with_policy(policy))
    template.resource_count_is("AWS::CloudFront::ResponseHeadersPolicy", 1)


def test_custom_policy_keeps_the_multi_tenant_distribution_settings(tmp_path):
    template = build(tmp_path, _with_policy(CUSTOM_POLICY))
    distribution = _distribution(template)
    for refused in ("Aliases", "IPV6Enabled", "PriceClass", "CNAMEs", "Staging"):
        assert refused not in distribution
    assert distribution["ConnectionMode"] == "tenant-only"


def test_custom_policy_with_the_same_config_gives_the_same_template(tmp_path):
    first = build(tmp_path / "a", _with_policy(CUSTOM_POLICY)).to_json()
    second = build(tmp_path / "b", _with_policy(CUSTOM_POLICY)).to_json()
    assert first == second


@pytest.mark.parametrize(
    "policy, message",
    [
        ({"name": "x"}, "needs a"),
        ({"security_headers": {"content_security_policy": {"report_only": True}}}, "value is required"),
        ({"security_headers": {"nope": {}}}, "Unknown security_headers"),
        ({"security_headers": {"frame_options": {"value": "ALLOW"}}}, "DENY or SAMEORIGIN"),
        ({"bogus": 1, "security_headers": {"content_type_options": {}}}, "unknown keys"),
    ],
)
def test_bad_custom_policy_is_rejected(tmp_path, policy, message):
    with pytest.raises(ValueError, match=message):
        build(tmp_path, _with_policy(policy))
