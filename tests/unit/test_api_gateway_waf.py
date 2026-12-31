"""
A WAF WebACL for the REST API stage (NE-2072).

``api_gateway.waf`` is opt-in. A config without it, or with ``enabled`` false, creates no
WebACL. When on, a per-IP rate-limit rule is scoped to one path (and optional methods), AWS
managed rule groups default to count mode, and the WebACL is attached to the stage.

Maintainers: Eric Wilson
MIT License.  See Project Root for the license information.
"""

from typing import Any, Dict, List, Optional
from unittest.mock import patch

import pytest
from aws_cdk import App

from cdk_factory.configurations.deployment import DeploymentConfig
from cdk_factory.configurations.resources.api_gateway_waf import ApiGatewayWafConfig
from cdk_factory.configurations.stack import StackConfig
from cdk_factory.stack_library.api_gateway.api_gateway_stack import ApiGatewayStack
from cdk_factory.workload.workload_factory import WorkloadConfig
from utils.synth_test_utils import get_resources_by_type

ROUTES = [
    {"path": "/v3/users", "method": "GET", "lambda_name": "get-users", "authorization_type": "COGNITO"},
    {"path": "/v3/app/sso/discover", "method": "POST", "lambda_name": "discover", "skip_authorizer": True},
]
FOLDERS = {"get-users": "users", "discover": "app-settings"}

SSO_RULE = {
    "name": "sso-discover-per-ip",
    "path": "/v3/app/sso/discover",
    "methods": ["POST"],
    "limit": 20,
    "window_seconds": 300,
}
MANAGED = [
    {"name": "AWSManagedRulesCommonRuleSet"},
    {"name": "AWSManagedRulesKnownBadInputsRuleSet"},
]


def _synth(waf: Optional[Any], nested: bool = True) -> Dict[str, Any]:
    app = App()
    workload = WorkloadConfig(
        {
            "workload": {
                "name": "test-workload",
                "devops": {"name": "test-devops", "account": "123456789012",
                           "region": "us-east-1", "commands": []},
            },
        }
    )
    api: Dict[str, Any] = {
        "name": "test-api",
        "api_type": "REST",
        "endpoint_types": ["REGIONAL"],
        "stage_name": "api",
        "cognito_authorizer": {
            "name": "CognitoAuth",
            "user_pool_arn": "arn:aws:cognito-idp:us-east-1:123456789012:userpool/us-east-1_TestPool",
        },
    }
    if waf is not None:
        api["waf"] = waf
    if nested:
        api["nested_stacks"] = {"enabled": True, "grouping": {"users": ["users"], "settings": ["app-settings"]}}
    stack_config = StackConfig(
        {
            "name": "api-gateway-test",
            "module": "api_gateway_library_module",
            "enabled": True,
            "ssm": {
                "namespace": "test/api-gateway",
                "auto_export": True,
                "imports": {"lambda_namespace": "test/lambdas", "cognito_namespace": "test/cognito"},
            },
            "api_gateway": api,
        },
        workload=workload.dictionary,
    )
    deployment = DeploymentConfig(
        workload=workload.dictionary, deployment={"name": "test-deployment", "environment": "dev"}
    )
    stack = ApiGatewayStack(app, "TestWaf")
    with (
        patch.object(stack, "_resolve_lambda_folder", side_effect=lambda n: FOLDERS.get(n, "")),
        patch.object(stack, "_discover_routes_from_dependencies", return_value=[dict(r) for r in ROUTES]),
    ):
        stack.build(stack_config, deployment, workload)
    return app.synth().get_stack_by_name(stack.stack_name).template


def _props(resource: Dict[str, Any]) -> Dict[str, Any]:
    return resource["resource"]["Properties"] if "resource" in resource else resource["Properties"]


def _rules(template: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    (web_acl,) = get_resources_by_type(template, "AWS::WAFv2::WebACL")
    return {r["Name"]: r for r in _props(web_acl)["Rules"]}


class TestOffByDefault:
    @pytest.mark.parametrize("waf", [None, {}, {"enabled": False, "rate_limit_rules": [SSO_RULE]},
                                     {"enabled": "false", "rate_limit_rules": [SSO_RULE]}])
    @pytest.mark.parametrize("nested", [True, False])
    def test_no_web_acl_unless_enabled(self, waf, nested):
        template = _synth(waf, nested=nested)
        assert get_resources_by_type(template, "AWS::WAFv2::WebACL") == []
        assert get_resources_by_type(template, "AWS::WAFv2::WebACLAssociation") == []


class TestRateLimitRule:
    def test_web_acl_is_regional_and_allows_by_default(self):
        template = _synth({"rate_limit_rules": [SSO_RULE]})
        (web_acl,) = get_resources_by_type(template, "AWS::WAFv2::WebACL")
        props = _props(web_acl)
        assert props["Scope"] == "REGIONAL"
        assert props["DefaultAction"] == {"Allow": {}}
        assert props["VisibilityConfig"]["CloudWatchMetricsEnabled"] is True

    def test_rule_limits_each_ip_on_one_path_and_method(self):
        rule = _rules(_synth({"rate_limit_rules": [SSO_RULE]}))["sso-discover-per-ip"]

        rate = rule["Statement"]["RateBasedStatement"]
        assert rate["Limit"] == 20
        assert rate["AggregateKeyType"] == "IP"
        assert rate["EvaluationWindowSec"] == 300

        # Only the lookup path, and only POST: other routes are not counted.
        parts = rate["ScopeDownStatement"]["AndStatement"]["Statements"]
        path, method = [p["ByteMatchStatement"] for p in parts]
        assert path["SearchString"] == "/v3/app/sso/discover"
        assert path["FieldToMatch"] == {"UriPath": {}}
        assert path["PositionalConstraint"] == "ENDS_WITH"
        assert method["SearchString"] == "POST"
        assert method["FieldToMatch"] == {"Method": {}}

    def test_blocked_requests_get_429_with_retry_after(self):
        rule = _rules(_synth({"rate_limit_rules": [SSO_RULE]}))["sso-discover-per-ip"]
        response = rule["Action"]["Block"]["CustomResponse"]
        assert response["ResponseCode"] == 429
        assert {"Name": "retry-after", "Value": "300"} in response["ResponseHeaders"]

    def test_the_rule_publishes_a_metric(self):
        rule = _rules(_synth({"rate_limit_rules": [SSO_RULE]}))["sso-discover-per-ip"]
        assert rule["VisibilityConfig"]["CloudWatchMetricsEnabled"] is True
        assert rule["VisibilityConfig"]["MetricName"].endswith("sso-discover-per-ip")

    def test_count_action_does_not_block(self):
        rule = _rules(_synth({"rate_limit_rules": [{**SSO_RULE, "action": "count"}]}))["sso-discover-per-ip"]
        assert rule["Action"] == {"Count": {}}

    def test_a_path_only_rule_has_no_method_filter(self):
        rule = _rules(_synth({"rate_limit_rules": [{**SSO_RULE, "methods": []}]}))["sso-discover-per-ip"]
        scope_down = rule["Statement"]["RateBasedStatement"]["ScopeDownStatement"]
        assert "ByteMatchStatement" in scope_down


class TestManagedRuleGroups:
    def test_groups_start_in_count_mode(self):
        rules = _rules(_synth({"rate_limit_rules": [SSO_RULE], "managed_rule_groups": MANAGED}))
        common = rules["AWS-AWSManagedRulesCommonRuleSet"]
        assert common["OverrideAction"] == {"Count": {}}
        statement = common["Statement"]["ManagedRuleGroupStatement"]
        assert statement["VendorName"] == "AWS"
        assert statement["Name"] == "AWSManagedRulesCommonRuleSet"

    def test_block_mode_keeps_the_group_actions(self):
        groups = [{"name": "AWSManagedRulesCommonRuleSet", "mode": "block"}]
        rules = _rules(_synth({"managed_rule_groups": groups}))
        assert rules["AWS-AWSManagedRulesCommonRuleSet"]["OverrideAction"] == {"None": {}}

    def test_rate_rule_comes_before_managed_groups(self):
        rules = _rules(_synth({"rate_limit_rules": [SSO_RULE], "managed_rule_groups": MANAGED}))
        assert rules["sso-discover-per-ip"]["Priority"] < rules["AWS-AWSManagedRulesCommonRuleSet"]["Priority"]
        priorities = [r["Priority"] for r in rules.values()]
        assert len(set(priorities)) == len(priorities)


class TestAssociation:
    @pytest.mark.parametrize("nested", [True, False])
    def test_web_acl_is_attached_to_the_stage(self, nested):
        template = _synth({"rate_limit_rules": [SSO_RULE]}, nested=nested)
        (association,) = get_resources_by_type(template, "AWS::WAFv2::WebACLAssociation")
        props = _props(association)
        text = str(props["ResourceArn"])
        assert "/restapis/" in text and "/stages/" in text
        assert "Fn::GetAtt" in str(props["WebACLArn"])

    def test_association_waits_for_the_stage(self):
        template = _synth({"rate_limit_rules": [SSO_RULE]})
        (association,) = get_resources_by_type(template, "AWS::WAFv2::WebACLAssociation")
        resource = association["resource"] if "resource" in association else association
        depends_on = resource.get("DependsOn", [])
        assert any("apigatewaystage" in d.lower() or "stage" in d.lower() for d in depends_on)


class TestLogging:
    def test_logging_is_off_by_default(self):
        template = _synth({"rate_limit_rules": [SSO_RULE]})
        assert get_resources_by_type(template, "AWS::WAFv2::LoggingConfiguration") == []

    def test_logging_uses_a_waf_log_group_and_hides_credentials(self):
        template = _synth({"rate_limit_rules": [SSO_RULE], "logging": {"enabled": True, "retention_days": 30}})
        # The stage has its own access-log group; pick the WAF one.
        (group,) = [
            g for g in get_resources_by_type(template, "AWS::Logs::LogGroup")
            if str(_props(g).get("LogGroupName", "")).startswith("aws-waf-logs-")
        ]
        assert _props(group)["RetentionInDays"] == 30
        (logging_config,) = get_resources_by_type(template, "AWS::WAFv2::LoggingConfiguration")
        hidden = [f["SingleHeader"]["Name"] for f in _props(logging_config)["RedactedFields"]]
        assert hidden == ["authorization", "cookie"]


class TestConfigValidation:
    def test_missing_block_is_disabled(self):
        assert ApiGatewayWafConfig.from_dict(None).enabled is False

    def test_placeholder_text_for_enabled(self):
        assert ApiGatewayWafConfig.from_dict({"enabled": "true", "rate_limit_rules": [SSO_RULE]}).enabled is True
        assert ApiGatewayWafConfig.from_dict({"enabled": "false"}).enabled is False

    def test_enabled_without_any_rules_is_an_error(self):
        with pytest.raises(ValueError, match="no rate_limit_rules"):
            ApiGatewayWafConfig.from_dict({"enabled": True})

    @pytest.mark.parametrize(
        "change,message",
        [
            ({"limit": 5}, "at least 10"),
            ({"window_seconds": 45}, "window_seconds"),
            ({"path": "v3/app"}, "start with '/'"),
            ({"name": ""}, "'name' is required"),
            ({"methods": ["FETCH"]}, "unknown method"),
            ({"action": "drop"}, "'block' or 'count'"),
            ({"path_match": "regex"}, "path_match"),
        ],
    )
    def test_bad_rate_limit_rules_are_rejected(self, change, message):
        with pytest.raises(ValueError, match=message):
            ApiGatewayWafConfig.from_dict({"rate_limit_rules": [{**SSO_RULE, **change}]})

    def test_duplicate_rule_names_are_rejected(self):
        with pytest.raises(ValueError, match="duplicate"):
            ApiGatewayWafConfig.from_dict({"rate_limit_rules": [SSO_RULE, SSO_RULE]})

    def test_bad_managed_group_mode_is_rejected(self):
        with pytest.raises(ValueError, match="'count' or 'block'"):
            ApiGatewayWafConfig.from_dict({"managed_rule_groups": [{"name": "X", "mode": "off"}]})

    def test_duplicate_priorities_are_rejected_at_synth(self):
        rules = [SSO_RULE, {**SSO_RULE, "name": "other", "priority": 10}]
        with pytest.raises(ValueError, match="priorities must be unique"):
            _synth({"rate_limit_rules": [{**rules[0], "priority": 10}, rules[1]]})
