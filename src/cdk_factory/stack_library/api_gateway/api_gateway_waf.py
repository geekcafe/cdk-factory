"""
An AWS WAF WebACL for a REST API stage (NE-2072).

Builds a REGIONAL WebACL from ``ApiGatewayWafConfig`` and associates it with the API stage.
Per-IP rate-limit rules are scoped to one path (and optional methods), so other routes are
not limited by them. AWS managed rule groups default to count mode. Every rule publishes
CloudWatch metrics (``<metric prefix>-<rule>``), so blocked and counted requests can be seen.

Maintainers: Eric Wilson
MIT License. See Project Root for license information.
"""

from typing import Any, Dict, List, Optional

from aws_cdk import Aws, RemovalPolicy
from aws_cdk import aws_logs as logs
from aws_cdk import aws_wafv2 as wafv2
from constructs import Construct

from cdk_factory.configurations.resources.api_gateway_waf import (
    ApiGatewayWafConfig,
    ManagedRuleGroup,
    RateLimitRule,
    _POSITIONS,
)

# CloudWatch Logs retention values the L2 construct accepts.
_RETENTION = {
    1: logs.RetentionDays.ONE_DAY,
    7: logs.RetentionDays.ONE_WEEK,
    14: logs.RetentionDays.TWO_WEEKS,
    30: logs.RetentionDays.ONE_MONTH,
    60: logs.RetentionDays.TWO_MONTHS,
    90: logs.RetentionDays.THREE_MONTHS,
    180: logs.RetentionDays.SIX_MONTHS,
    365: logs.RetentionDays.ONE_YEAR,
}


def _visibility(metric_name: str) -> Dict[str, Any]:
    return {
        "cloudWatchMetricsEnabled": True,
        "sampledRequestsEnabled": True,
        "metricName": metric_name,
    }


def _metric_name(*parts: str) -> str:
    """A CloudWatch-safe metric name (letters, digits, dash and underscore)."""
    text = "-".join(parts)
    return "".join(c if c.isalnum() or c in "-_" else "-" for c in text)[:128]


def _path_statement(rule: RateLimitRule) -> Dict[str, Any]:
    return {
        "byteMatchStatement": {
            "searchString": rule.path,
            "fieldToMatch": {"uriPath": {}},
            "textTransformations": [{"priority": 0, "type": "NONE"}],
            "positionalConstraint": _POSITIONS[rule.path_match],
        }
    }


def _method_statement(methods: List[str]) -> Dict[str, Any]:
    matches = [
        {
            "byteMatchStatement": {
                "searchString": method,
                "fieldToMatch": {"method": {}},
                "textTransformations": [{"priority": 0, "type": "NONE"}],
                "positionalConstraint": "EXACTLY",
            }
        }
        for method in methods
    ]
    return matches[0] if len(matches) == 1 else {"orStatement": {"statements": matches}}


def rate_limit_rule(rule: RateLimitRule, metric_prefix: str) -> Dict[str, Any]:
    """A rate-based rule for one path, counted per source IP."""
    scope_down: Dict[str, Any] = _path_statement(rule)
    if rule.methods:
        scope_down = {"andStatement": {"statements": [scope_down, _method_statement(rule.methods)]}}

    if rule.action == "block":
        action: Dict[str, Any] = {
            "block": {
                "customResponse": {
                    "responseCode": rule.response_code,
                    "responseHeaders": [{"name": "retry-after", "value": str(rule.window_seconds)}],
                }
            }
        }
    else:
        action = {"count": {}}

    return {
        "name": rule.name,
        "priority": rule.priority,
        "action": action,
        "statement": {
            "rateBasedStatement": {
                "limit": rule.limit,
                "aggregateKeyType": "IP",
                "evaluationWindowSec": rule.window_seconds,
                "scopeDownStatement": scope_down,
            }
        },
        "visibilityConfig": _visibility(_metric_name(metric_prefix, rule.name)),
    }


def managed_rule_group_rule(group: ManagedRuleGroup, metric_prefix: str) -> Dict[str, Any]:
    """An AWS managed rule group. In count mode its own actions are overridden to count."""
    return {
        "name": f"{group.vendor}-{group.name}",
        "priority": group.priority,
        "overrideAction": {"count": {}} if group.mode == "count" else {"none": {}},
        "statement": {
            "managedRuleGroupStatement": {
                "vendorName": group.vendor,
                "name": group.name,
                "excludedRules": [{"name": r} for r in group.excluded_rules],
            }
        },
        "visibilityConfig": _visibility(_metric_name(metric_prefix, group.vendor, group.name)),
    }


class ApiGatewayWaf:
    """Creates the WebACL, its association with the stage, and optional logging."""

    @staticmethod
    def create(
        scope: Construct,
        id_prefix: str,
        waf_config: ApiGatewayWafConfig,
        rest_api_id: str,
        stage: Any,
        default_name: str,
    ) -> Optional[wafv2.CfnWebACL]:
        """Build the WebACL for ``stage``. Returns None when WAF is not enabled."""
        if not waf_config.enabled:
            return None

        name = waf_config.name or f"{default_name}-waf"
        metric_prefix = _metric_name(name)
        rules: List[Dict[str, Any]] = [
            rate_limit_rule(r, metric_prefix) for r in waf_config.rate_limit_rules
        ] + [managed_rule_group_rule(g, metric_prefix) for g in waf_config.managed_rule_groups]

        priorities = [r["priority"] for r in rules]
        if len(set(priorities)) != len(priorities):
            raise ValueError(
                f"api_gateway.waf: rule priorities must be unique (got {sorted(priorities)})"
            )

        web_acl = wafv2.CfnWebACL(
            scope,
            f"{id_prefix}-web-acl",
            name=name,
            scope="REGIONAL",
            description="Rate limits and managed rules for the API (NE-2072)",
            default_action={"allow": {}},
            visibility_config=_visibility(metric_prefix),
            rules=rules,
        )

        # A REST API stage: arn:aws:apigateway:<region>::/restapis/<id>/stages/<stage>
        stage_arn = (
            f"arn:{Aws.PARTITION}:apigateway:{Aws.REGION}::/restapis/{rest_api_id}"
            f"/stages/{stage.stage_name}"
        )
        association = wafv2.CfnWebACLAssociation(
            scope,
            f"{id_prefix}-web-acl-association",
            resource_arn=stage_arn,
            web_acl_arn=web_acl.attr_arn,
        )
        # The stage has to exist before the WebACL can be attached to it.
        association.node.add_dependency(stage)

        if waf_config.logging.enabled:
            ApiGatewayWaf._add_logging(scope, id_prefix, name, web_acl, waf_config)

        return web_acl

    @staticmethod
    def _add_logging(
        scope: Construct,
        id_prefix: str,
        name: str,
        web_acl: wafv2.CfnWebACL,
        waf_config: ApiGatewayWafConfig,
    ) -> None:
        days = waf_config.logging.retention_days
        if days not in _RETENTION:
            raise ValueError(
                f"api_gateway.waf.logging.retention_days must be one of {sorted(_RETENTION)} (got {days})"
            )
        # AWS WAF only accepts a log group whose name starts with "aws-waf-logs-".
        log_group = logs.LogGroup(
            scope,
            f"{id_prefix}-web-acl-logs",
            log_group_name=f"aws-waf-logs-{name}",
            retention=_RETENTION[days],
            removal_policy=RemovalPolicy.RETAIN,
        )
        wafv2.CfnLoggingConfiguration(
            scope,
            f"{id_prefix}-web-acl-logging",
            resource_arn=web_acl.attr_arn,
            log_destination_configs=[log_group.log_group_arn],
            # Keep credentials out of the log.
            redacted_fields=[
                # ``singleHeader`` is passed through untouched, so its key is spelled as
                # CloudFormation spells it.
                {"singleHeader": {"Name": "authorization"}},
                {"singleHeader": {"Name": "cookie"}},
            ],
        )
