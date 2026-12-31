# API Gateway WAF (NE-2072)

`api_gateway.waf` puts an AWS WAF WebACL in front of a REST API stage. It is off unless
`enabled` is true, so existing configs synthesize the same templates.

The WebACL is REGIONAL and is attached to the stage with a `WebACLAssociation`. It works with
`nested_stacks` on or off. It does not apply to `api_type: HTTP`.

## Example

```json
"waf": {
  "enabled": "{{ENABLE_API_WAF}}",
  "rate_limit_rules": [
    {
      "name": "sso-discover-per-ip",
      "path": "/v3/app/sso/discover",
      "methods": ["POST"],
      "limit": 20,
      "window_seconds": 300
    }
  ],
  "managed_rule_groups": [
    { "name": "AWSManagedRulesCommonRuleSet" },
    { "name": "AWSManagedRulesKnownBadInputsRuleSet" }
  ],
  "logging": { "enabled": false, "retention_days": 90 }
}
```

## Settings

| Key | Default | Meaning |
|---|---|---|
| `enabled` | `true` when the block exists | Bool, or placeholder text `true` / `false` |
| `name` | `<api name>-waf` | WebACL name and metric prefix |
| `rate_limit_rules[].name` | required | Unique rule name |
| `rate_limit_rules[].path` | required | Starts with `/` |
| `rate_limit_rules[].path_match` | `ends_with` | `ends_with`, `exact`, `starts_with`, `contains` |
| `rate_limit_rules[].methods` | all | Only these methods are counted |
| `rate_limit_rules[].limit` | required | Requests per IP in the window. WAF minimum is 10 |
| `rate_limit_rules[].window_seconds` | `300` | One of 60, 120, 300, 600 |
| `rate_limit_rules[].action` | `block` | `block` answers `response_code` (default 429) with `retry-after`; `count` only records |
| `rate_limit_rules[].priority` | 10, 20, ... | Must be unique across all rules |
| `managed_rule_groups[].name` | required | For example `AWSManagedRulesCommonRuleSet` |
| `managed_rule_groups[].vendor` | `AWS` | |
| `managed_rule_groups[].mode` | `count` | `count` records matches. `block` keeps the group's own actions |
| `managed_rule_groups[].excluded_rules` | none | Rules in the group to switch off |
| `logging.enabled` | `false` | Writes to a log group named `aws-waf-logs-<name>` |
| `logging.retention_days` | `90` | 1, 7, 14, 30, 60, 90, 180 or 365 |

## Notes

- The path is matched with `ends_with` by default, so a custom domain base path or a stage prefix
  in front of the route does not stop the rule from matching.
- Rate-limit rules are checked first (priority 10 and up), managed groups after (100 and up).
- Every rule publishes the CloudWatch metrics `BlockedRequests`, `AllowedRequests` and
  `CountedRequests` under the metric name `<name>-<rule>`. Use them to see what a rule did.
- Start new managed groups in `count` mode, read the counts for a while, then switch to `block`.
- Logging needs permission to put a CloudWatch Logs resource policy for the delivery. The log
  group is retained when the stack is deleted.
- WAF is billed per WebACL, per rule and per million requests. Estimate before turning it on
  everywhere.
