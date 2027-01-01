# Changelog

All notable changes to cdk-factory are documented here.

## [Unreleased]

### Added
All of these are opt-in; existing configs synthesize the same templates.
- **Cognito custom sender triggers** (`cognito_trigger_attachment`): `CustomEmailSender=` and
  `CustomSMSSender=` in `COGNITO_TRIGGERS` now write the `{"LambdaVersion": "V1_0", "LambdaArn": ...}`
  entry Cognito expects, plus `LambdaConfig.KMSKeyID`. The key comes from
  `COGNITO_CUSTOM_SENDER_KMS_KEY_ARN`, or from `COGNITO_CUSTOM_SENDER_KMS_KEY_ALIAS`, which is created
  (with rotation) when missing. Without a key the attachment fails instead of half-configuring the pool.
- **Lambda `role_tags`**: `{"key": "value"}` tags on a Lambda's execution role. Role tags are principal
  tags, so a trust policy in another account can match them with `aws:PrincipalTag`.
- **API Gateway WAF** (`api_gateway.waf`): a REGIONAL WAFv2 WebACL attached to the REST API stage.
  `rate_limit_rules` limit each IP on one path (and optional methods), for example 20 requests per 5
  minutes on a public lookup route, and answer 429 with `retry-after`. `managed_rule_groups` adds AWS
  managed rule groups, in count mode by default. Every rule publishes CloudWatch metrics; `logging`
  optionally writes a `aws-waf-logs-*` log group with the `authorization` and `cookie` headers redacted.
  Works for both the nested-stacks and the plain build. Off unless `enabled` is true (a placeholder
  such as `"{{ENABLE_API_WAF}}"` works). See `docs/api-gateway-waf.md`.
- **`lambda_deploy_role.additional_statements`**: optional extra IAM statements (`sid`, `actions`, `resources`)
  on the cross-account deploy role, for pipeline post-steps such as attaching Cognito triggers.
- **API Gateway nested stacks `lambda_permission_mode`**: `api_gateway.nested_stacks.lambda_permission_mode:
  "per_function"` grants one `{api-id}/*/*/*` invoke permission per Lambda per route group, instead
  of three per route (method, test-invoke and scoped copies). Keeps a Lambda that serves many routes
  under the 20KB Lambda resource-policy limit. Default `per_route` is unchanged; other values raise
  a `ValueError` at synth.
- **`multi_tenant_site_hosting` path redirects**: `distribution.path_redirects: true` (needs
  `redirect_store: true`) adds a per-path lookup to the viewer-request function. Entries are
  `p|<host><path>` to `<status>|<target>` in the KeyValueStore; a hit answers with a real
  301, 302, 307 or 308 and a `Location` header. Off by default; the function code is unchanged when off.
- **CloudFront custom security headers** (`CloudFrontDistributionConstruct`):
  `cloudfront.response_headers_policy` objects accept a `security_headers` block
  (`strict_transport_security`, `frame_options`, `content_type_options`, `referrer_policy`,
  `content_security_policy`) and a `custom_headers` array (`header`, `value`, `override`).
  Each entry has an `enabled` flag (default true) so a header can be switched off without
  deleting its settings. A CSP with `report_only: true` is emitted as
  `Content-Security-Policy-Report-Only`. Can be combined with `cors`. Invalid values raise
  a `ValueError` at synth.
- **`multi_tenant_site_hosting` custom error pages**: `distribution.custom_error_responses`
  maps origin 403/404 to a page in the tenant's origin path (default `/404.html`, status
  404) with `error_caching_min_ttl`.
- **Permission `conditions`**: structured and inline permissions accept an IAM
  `conditions` block. New S3 action `list` grants `s3:ListBucket` on the bucket only, so
  an `s3:prefix` `StringLike` condition can limit listing to given prefixes.
- **Lambda log retention**: `log_retention_days` per function and
  `lambda_log_retention_days` per deployment. The default stays 30 days. Unsupported
  values raise a `ValueError`.
- **`monitoring_stack`**: `alarm_presets` (`sqs_dlq`, `lambda_errors`, `api_5xx`,
  `cloudfront_5xx`) with targets from config or SSM (`<key>_ssm`, deploy-time
  reference), `email_from_env` on SNS topics, and `{"ssm": path}` alarm actions for
  existing topics. Alarm actions on regular alarms accept the same `{"ssm": path}`.
- **`monitoring_stack` presets**: `lambda_duration` (function name from config or SSM,
  `statistic` default `p95`, threshold in ms, default 3000) and `dynamodb_system_errors` /
  `dynamodb_throttled_requests` (one metric-math alarm, `SUM(METRICS())`, over the table's
  `TableName` plus `Operation` metrics; `operations` optional, at most 10). Regular alarms
  accept a `metric_math` block.
- **`monitoring_stack` widget dimensions from SSM**: `graph` and `number` widget dimension
  values written as `"{{ssm:/path}}"` become deploy-time SSM references (no synth lookup).
- **`multi_tenant_site_hosting` custom response headers policy**:
  `distribution.response_headers_policy` also accepts an object with `security_headers`,
  `custom_headers` and `cors` blocks (same shape as the generic CloudFront construct),
  including a report-only Content-Security-Policy. The default stays the managed
  `SecurityHeaders` policy. The header builders moved to
  `constructs/cloudfront/response_headers_behaviors.py` (no behavior change).
- **`sqs_stack` DLQ alarm switch**: `"dead_letter_queue": {"alarm": false}` (standalone) or
  `"dlq_alarm": false` (inline) skips the built-in `<dlq-name>-messages` alarm, so a
  `monitoring_stack` `sqs_dlq` preset can own it without an "already exists" name clash.
  Default on.

### Fixed
- **`monitoring_stack` alarm dashboard widget**: `type: alarm` called
  `AlarmWidget(alarms=...)`, which raised a `TypeError` at synth (the CDK parameter is
  `alarm`). One alarm name now gives an `AlarmWidget`; several give an `AlarmStatusWidget`.
- **`api_gateway_stack` nested stacks keep the stage settings**: with `nested_stacks.enabled`
  the Stage was created without the settings the non-nested path builds from
  `deploy_options` (access log, logging level ERROR, data trace, metrics, tracing,
  throttling rate and burst). It now gets the same ones. A nested config that sets no
  `deploy_options` keeps the bare stage it had. A nested config that sets them gets them on
  its next deploy, including the access log group and the throttling defaults (1000/2000)
  when no throttling is given.
- **`sqs_stack` DLQ retention**: the dead letter queue's `message_retention_period_days`
  (standalone `dead_letter_queue` object, or inline `dlq_message_retention_period_days`) was
  read but ignored; every DLQ kept messages 14 days. It is now used. Unset still means 14
  days; a value outside 1 to 14 raises a `ValueError` at synth.

### Fixed
- **`monitoring_stack`**: an alarm on `AWS/CloudFront` metrics (such as the
  `cloudfront_5xx` preset) now raises a `ValueError` at synth when the stack region is
  not us-east-1, because those metrics exist only there and the alarm would never fire.
## [1.20.2] — 2026-12-10

### Added
- **Bucket `removal_policy: "retain_except_on_create"`** (`DeletionPolicy:
  RetainExceptOnCreate`). The bucket is kept on updates and stack deletion like
  `retain`, but when the stack's first create fails CloudFormation deletes it
  instead of leaving an orphaned bucket whose name blocks the next deploy. Opt-in:
  the default stays `retain`, so existing buckets get no diff. The
  `multi_tenant_site_hosting` example uses it.

## [1.20.1] — 2026-12-10

### Fixed
- **`multi_tenant_site_hosting` deploys.** The distribution set `IPV6Enabled`,
  which CloudFront refuses on a multi-tenant distribution (400 InvalidRequest:
  "You can't specify the IsIPV6Enabled field for a multi-tenant distribution"),
  so the stack failed to create. IPv6 is set on the connection group, as before.

## [1.20.0] — 2026-12-10

Also holds changes from earlier 1.1x releases that were not given their own heading.

### Added
- **`lambda_layer_stack`**: builds Lambda layers from requirements files
  (Linux wheels for the runtime and architecture, boto3/botocore pruned) and
  writes each version ARN to SSM. Functions reference it with `ssm_layer_arns`,
  so many functions can share one copy of their dependencies and `cdk.out`
  stays under the CodePipeline artifact limit. See `docs/stack-modules.md`.

### Fixed
- **Lambda layer order is stable.** Removing duplicate layers used a `set`, so
  a function's `Layers` order could change between synths. The configured order
  is now kept.

### Changed
- **Cognito identity providers are retained by default.** Each provider in
  `cognito.identity_providers` now gets `DeletionPolicy: Retain` and
  `UpdateReplacePolicy: Retain`, so removing it from the config (or turning
  `DEPLOY_SSO` off) no longer deletes it from Cognito. Set
  `"removal_policy": "destroy"` on a provider for the old behavior. The next
  deploy shows a policy-only diff on each provider (no replacement). The policy
  must be deployed before a provider is removed: CloudFormation applies the
  policy of the template already in place.

## [1.11.0] — 2026-09-09

> ⚠️ **Upgrade impact:** This release makes SSM-import CloudFormation logical IDs
> deterministic. Upgrading from any earlier 1.10.x will produce a **one-time**
> CloudFormation diff on stacks that import SSM parameters. Most changes are
> cosmetic (a parameter's logical ID is renamed, resolved value unchanged), but
> where an SSM-imported value feeds a **replacement-sensitive** property the
> update can cascade into a resource replacement. **Run `cdk diff` before
> deploying** and see `MIGRATION.md` → "Deterministic SSM logical IDs (1.11.0)".

### Added
- **RDS `secret_logical_id_override`** (`rds` config): pins the generated
  credentials secret's (`AWS::SecretsManager::Secret`) CloudFormation logical ID
  to an explicit value. Use it to preserve an already-deployed credentials secret
  when a construct-path change (naming refactor, or moving a stack in/out of a
  pipeline Stage) would otherwise change the auto-generated logical ID and force
  CloudFormation to REPLACE the secret (destroy + recreate with a new password).
  Unset for new stacks. See `MIGRATION.md`.
- **CloudFront `response_headers_policy`** support in `CloudFrontDistributionConstruct`
  (the `cdn_stack` / `website_library_module` path) — matches the existing support
  in `cloudfront_library_module`. Accepts a managed policy name
  (`CORS-With-Preflight`, `CORS-And-SecurityHeaders`, `SecurityHeaders`) or a
  custom `cors` block. Attached to the default behavior; enables CDN-only S3
  distributions to serve cross-origin assets (fonts, etc.) with CORS.
- **CloudFront cross-stack OAC grant** in `CloudFrontDistributionConstruct`:
  `grant_read` block (`distribution_arns` + `fallback_to_account`) and legacy
  `grant_read_to_account` / `grant_read_to_distribution_arns`. Lets the S3 bucket
  owner stack grant OAC `s3:GetObject` to distributions defined in OTHER stacks
  (which import the bucket and therefore cannot author its policy). Account-scoped
  grant is greenfield-safe (no cross-stack ordering dependency).

### Changed
- **Deterministic SSM import logical IDs (upgrade-impacting).** All construct IDs
  for imported SSM parameters previously used Python's builtin `hash(path)`, which
  is randomized per process via `PYTHONHASHSEED`. That produced a DIFFERENT
  CloudFormation logical ID for the same SSM parameter on every `cdk synth`,
  causing resources that reference those parameters (e.g. an ECS service's
  `CapacityProviderStrategy` / `LoadBalancers`) to appear changed on every deploy —
  triggering spurious updates and, in the ECS case, a cascade that recreated the
  service's Application Auto Scaling target-tracking policies and failed with
  "Only one TargetTrackingScaling policy for a given metric specification is
  allowed." Replaced with a stable content hash
  (`int(hashlib.sha1(path.encode()).hexdigest(), 16) % 10000`) across:
  `interfaces/standardized_ssm_mixin.py` (`resolve_ssm_value`),
  `stack_library/ecs/ecs_service_stack.py`,
  `stack_library/cloudfront/cloudfront_stack.py`,
  `stack_library/security_group/security_group_full_stack.py`,
  `constructs/cloudfront/cloudfront_distribution_construct.py`,
  `stack_library/route53/route53_stack.py`,
  `stack_library/api_gateway/api_gateway_stack.py`,
  `stack_library/api_gateway/api_gateway_route_group_nested_stack.py`,
  `utilities/api_gateway_integration_utility.py`.

### Removed
- None

### Fixed
- **RDS credentials secret no longer silently at risk of replacement** on
  construct-path changes when `secret_logical_id_override` is set (see Added).

## [1.0.5] — 2026-04-21

### Added


- Structured `parameter_store` permission: `{"parameter_store": "read", "path": "/my-app/dev/cognito/*"}` — scoped SSM read with wildcard paths instead of blanket `"parameter_store_read"`.
- Warning message when `__inherits__` path falls through to dot-path resolution.

### Changed
- None
### Removed
- None
### Fixed
- None



## [1.0.4] — 2026-04-20

### Added

- `additional_permissions` and `additional_environment_variables` at the Lambda stack level — merged into every resource before CDK constructs are created. Resource-level entries take precedence.
- `skip_stack_defaults` flag on individual Lambda resources — opt out of stack-level merging.
- `merge_defaults.py` utility module — pure functions for permission/env var merging with `permission_key()` deduplication.
- `CdkConfig.save_config_snapshot()` — re-saves `.dynamic/config.json` after all stacks build, reflecting post-merge state.
- `CdkConfig._resolve_lambda_config_paths()` — resolves SQS consumer queue discovery at config load time from the already-resolved in-memory config. Replaces the old file-based runtime discovery.
- Better error messages in `JsonLoadingUtility.get_nested_config()` — descriptive errors for invalid `__inherits__` paths instead of cryptic `KeyError: ''`.

### Changed

- `auto_name` default changed from `false` to `true` — CDK generates Lambda function names from the construct path by default. Set `"auto_name": false` for explicit naming.
- SQS consumer queue discovery moved from `SQSStack._discover_consumer_queues_from_lambda_configs()` (runtime file loading) to `CdkConfig._resolve_lambda_config_paths()` (config load time). Queues are now plain resolved data by the time `build()` runs.
- `WorkloadFactory.__generate_deployments()` calls `save_config_snapshot()` after all deployments complete.

### Removed

- `SQSStack._discover_consumer_queues_from_lambda_configs()` — replaced by config-time resolution in `CdkConfig`.

## [1.0.0] — 2026-04-19

First stable release. All breaking changes from the beta period are consolidated here.

### Breaking Changes

- **Declarative stack naming** — Removed `naming` block (`prefix`, `stack_pattern`, `build_stack_name()`). The `name` field in stack configs is now the literal CloudFormation stack name. Use `{{PLACEHOLDER}}` tokens for dynamic prefixes.
- **SSM config at top level only** — Nested SSM blocks (`dynamodb.ssm`, `bucket.ssm`, etc.) are rejected. SSM must be a top-level peer of `name` and `module`.
- **`ssm.enabled` removed** — Use `ssm.auto_export: true` instead.
- **`bucket.exists` removed** — Use `bucket.use_existing` instead.
- **`dependencies` key removed** — Use `depends_on` only.
- **`stack_name` key removed** — Use `name` for the actual stack name, `description` for labels.
- **`naming` block in deployment configs rejected** — Raises `ValueError` with migration guidance.
- **Unresolved placeholders are errors** — Any `{{...}}` tokens remaining after resolution raise a descriptive error.

### Added

- `ConfigValidator` class — validates all stack configs before CDK constructs are created
- JSON Schema validation — 10 schema files validate config structure, types, and required fields
- `SchemaRegistry` — loads and caches `.schema.json` files from `src/cdk_factory/schemas/`
- `SchemaValidator` — placeholder-aware validation using `jsonschema.Draft7Validator`
- Resource name validation — S3 (3-63 chars), DynamoDB (3-255 chars), Lambda (1-64 chars)
- `StackConfig.ssm_config`, `ssm_namespace`, `ssm_auto_export` properties
- `StackConfig.description` property
- `CdkDeploymentCommand.run_cdk_destroy()` — `destroy` operation for CLI
- `CdkDeploymentCommand` auto-discovery — built-in `deployment.*.json` scanning and `{{PLACEHOLDER}}` resolution
- `MIGRATION.md` — comprehensive migration guide with before/after examples
- Standardized SSM export path: `/{namespace}/{resource_type}/{stack_name}/{attribute}`
- Lambda SSM export path: `/{namespace}/lambda/{lambda_name}/arn`

### Removed

- `DeploymentConfig.naming_prefix` property
- `DeploymentConfig.stack_pattern` property
- `DeploymentConfig.build_stack_name()` method
- `S3BucketConfig.exists` property
- `validation/config_validator.py` (old broken validator)
- `TestNamingPatternDeterminism` test class

### Changed

- All stack modules read SSM from `stack_config.ssm_config` (top-level) instead of resource-nested blocks
- `StackConfig.dependencies` reads from `depends_on` key (was `dependencies`)
- Lambda SSM exports use `/{namespace}/lambda/{lambda_name}/arn` (no stack_name segment)
- `PipelineFactory.__setup_stacks()` uses `stack_config.name` directly as `stack_name` kwarg

## [0.200.2] — 2026-04-18

Last beta release before v1.0 standardization.

## [0.200.1] and earlier

Beta releases. See git history for details.
