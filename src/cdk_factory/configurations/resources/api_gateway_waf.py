"""
ApiGatewayWafConfig - an AWS WAF WebACL for a REST API stage (NE-2072).

Read from ``api_gateway.waf``. Everything is opt-in: a config without a ``waf`` block, or
with ``enabled`` false, creates no WebACL and the template is unchanged.

Example::

    "waf": {
      "enabled": "{{ENABLE_API_WAF}}",
      "rate_limit_rules": [
        {"name": "sso-discover-per-ip", "path": "/v3/app/sso/discover",
         "methods": ["POST"], "limit": 20, "window_seconds": 300}
      ],
      "managed_rule_groups": [
        {"name": "AWSManagedRulesCommonRuleSet"},
        {"name": "AWSManagedRulesKnownBadInputsRuleSet"}
      ]
    }

Maintainers: Eric Wilson
MIT License. See Project Root for license information.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

# WAF accepts these evaluation windows for a rate-based rule.
VALID_WINDOWS_SECONDS = (60, 120, 300, 600)
# WAF does not accept a rate limit below 10.
MIN_RATE_LIMIT = 10

_POSITIONS = {
    "ends_with": "ENDS_WITH",
    "exact": "EXACTLY",
    "starts_with": "STARTS_WITH",
    "contains": "CONTAINS",
}
_METHODS = ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS")


def _as_bool(value: Any, default: bool) -> bool:
    """Read a flag that may arrive as a bool or as the text of a placeholder."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("true", "1", "yes", "on"):
        return True
    if text in ("false", "0", "no", "off", ""):
        return False
    raise ValueError(f"api_gateway.waf: cannot read {value!r} as true or false")


@dataclass(frozen=True)
class RateLimitRule:
    """Block (or count) more than ``limit`` requests per IP in ``window_seconds`` for one path."""

    name: str
    path: str
    limit: int
    window_seconds: int
    path_match: str
    methods: List[str]
    action: str
    response_code: int
    priority: int


@dataclass(frozen=True)
class ManagedRuleGroup:
    """An AWS managed rule group. ``count`` mode records matches without blocking."""

    name: str
    vendor: str
    mode: str
    excluded_rules: List[str]
    priority: int


@dataclass(frozen=True)
class WafLogging:
    enabled: bool
    retention_days: int


@dataclass
class ApiGatewayWafConfig:
    enabled: bool = False
    name: Optional[str] = None
    rate_limit_rules: List[RateLimitRule] = field(default_factory=list)
    managed_rule_groups: List[ManagedRuleGroup] = field(default_factory=list)
    logging: WafLogging = WafLogging(enabled=False, retention_days=90)

    @classmethod
    def from_dict(cls, raw: Optional[Dict[str, Any]]) -> "ApiGatewayWafConfig":
        """Build from ``api_gateway.waf``. A missing block is a disabled config."""
        if not raw:
            return cls(enabled=False)
        if not isinstance(raw, dict):
            raise ValueError("api_gateway.waf must be an object")

        enabled = _as_bool(raw.get("enabled"), default=True)
        config = cls(enabled=enabled, name=raw.get("name"))
        if not enabled:
            return config

        config.rate_limit_rules = cls._read_rate_limit_rules(raw.get("rate_limit_rules") or [])
        config.managed_rule_groups = cls._read_managed_groups(raw.get("managed_rule_groups") or [])
        config.logging = cls._read_logging(raw.get("logging") or {})

        if not config.rate_limit_rules and not config.managed_rule_groups:
            raise ValueError(
                "api_gateway.waf is enabled but has no rate_limit_rules and no managed_rule_groups"
            )
        return config

    @staticmethod
    def _read_rate_limit_rules(items: List[Dict[str, Any]]) -> List[RateLimitRule]:
        rules: List[RateLimitRule] = []
        seen = set()
        for index, item in enumerate(items):
            label = f"api_gateway.waf.rate_limit_rules[{index}]"
            name = item.get("name")
            path = item.get("path")
            if not name:
                raise ValueError(f"{label}: 'name' is required")
            if name in seen:
                raise ValueError(f"{label}: duplicate rule name {name!r}")
            seen.add(name)
            if not path or not str(path).startswith("/"):
                raise ValueError(f"{label}: 'path' is required and must start with '/'")

            limit = int(item.get("limit", 0))
            if limit < MIN_RATE_LIMIT:
                raise ValueError(f"{label}: 'limit' must be at least {MIN_RATE_LIMIT} (a WAF minimum)")

            window = int(item.get("window_seconds", 300))
            if window not in VALID_WINDOWS_SECONDS:
                raise ValueError(
                    f"{label}: 'window_seconds' must be one of {list(VALID_WINDOWS_SECONDS)} (got {window})"
                )

            path_match = str(item.get("path_match", "ends_with")).lower()
            if path_match not in _POSITIONS:
                raise ValueError(f"{label}: 'path_match' must be one of {sorted(_POSITIONS)}")

            methods = [str(m).upper() for m in (item.get("methods") or [])]
            for method in methods:
                if method not in _METHODS:
                    raise ValueError(f"{label}: unknown method {method!r}")

            action = str(item.get("action", "block")).lower()
            if action not in ("block", "count"):
                raise ValueError(f"{label}: 'action' must be 'block' or 'count'")

            rules.append(
                RateLimitRule(
                    name=str(name),
                    path=str(path),
                    limit=limit,
                    window_seconds=window,
                    path_match=path_match,
                    methods=methods,
                    action=action,
                    response_code=int(item.get("response_code", 429)),
                    priority=int(item.get("priority", 10 + index * 10)),
                )
            )
        return rules

    @staticmethod
    def _read_managed_groups(items: List[Dict[str, Any]]) -> List[ManagedRuleGroup]:
        groups: List[ManagedRuleGroup] = []
        seen = set()
        for index, item in enumerate(items):
            label = f"api_gateway.waf.managed_rule_groups[{index}]"
            name = item.get("name")
            if not name:
                raise ValueError(f"{label}: 'name' is required")
            vendor = str(item.get("vendor", "AWS"))
            if (vendor, name) in seen:
                raise ValueError(f"{label}: duplicate rule group {vendor}/{name}")
            seen.add((vendor, name))

            # Count first: a new managed group should be watched before it blocks.
            mode = str(item.get("mode", "count")).lower()
            if mode not in ("count", "block"):
                raise ValueError(f"{label}: 'mode' must be 'count' or 'block'")

            groups.append(
                ManagedRuleGroup(
                    name=str(name),
                    vendor=vendor,
                    mode=mode,
                    excluded_rules=[str(r) for r in (item.get("excluded_rules") or [])],
                    priority=int(item.get("priority", 100 + index * 10)),
                )
            )
        return groups

    @staticmethod
    def _read_logging(raw: Dict[str, Any]) -> WafLogging:
        return WafLogging(
            enabled=_as_bool(raw.get("enabled"), default=False),
            retention_days=int(raw.get("retention_days", 90)),
        )
