# Stack Modules Reference

Each module is registered via `@register_stack("module_name")` and loaded dynamically from `stack_library/`.

## Common Patterns

These patterns apply to all stack modules.

### SSM Configuration

SSM is always a **top-level** block — never nested inside a resource block. See [configuration-reference.md](configuration-reference.md#ssm-configuration) for full details.

```json
{
  "ssm": {
    "auto_export": true,
    "namespace": "my-workload/{{DEPLOYMENT_NAMESPACE}}"
  }
}
```

- `auto_export` triggers automatic SSM parameter export (replaces the removed `enabled` key)
- `namespace` sets the SSM path prefix (falls back to `{workload_name}/{environment}` from deployment config)

### `use_existing`

All resource types use `use_existing` inside their resource block to import an existing AWS resource instead of creating one. When `use_existing` is `true`, the resource `name` is required.

```json
{ "dynamodb": { "name": "my-table", "use_existing": true } }
```

> The legacy `bucket.exists` key is removed. Use `bucket.use_existing`.

### `depends_on`

Stack dependencies are declared with `depends_on` (array of stack names). The `dependencies` key is no longer accepted.

```json
{ "depends_on": ["lambda-app-settings", "dynamodb-app-table"] }
```

---

## `dynamodb_stack`

DynamoDB table — create new or import existing.

```json
{
  "name": "{{WORKLOAD_NAME}}-{{DEPLOYMENT_NAMESPACE}}-dynamodb-app-table",
  "description": "DynamoDB table for core application data",
  "module": "dynamodb_stack",
  "enabled": true,
  "ssm": {
    "auto_export": true,
    "namespace": "my-workload/{{DEPLOYMENT_NAMESPACE}}"
  },
  "dynamodb": {
    "name": "{{DYNAMODB_APP_TABLE_NAME}}",
    "use_existing": "{{DYNAMODB_APP_USE_EXISTING}}",
    "gsi_count": 20,
    "ttl_attribute": "expires_at",
    "point_in_time_recovery": true,
    "enable_delete_protection": true,
    "replica_regions": ["us-west-2"]
  }
}
```

Auto-exports (when `auto_export: true`): `table_name`, `table_arn`

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `name` | string | — | **Required.** Table name (3–255 chars, alphanumeric + `_-\.`) |
| `use_existing` | bool | `false` | Import existing table instead of creating |
| `gsi_count` | int | `0` | Auto-generate N GSIs with standard naming (`gsi-N-pk`/`gsi-N-sk`) |
| `global_secondary_indexes` | array | `[]` | Named GSI definitions (cannot combine with `gsi_count`) |
| `ttl_attribute` | string? | — | Attribute name for TTL auto-deletion |
| `point_in_time_recovery` | bool | `true` | Enable PITR |
| `enable_delete_protection` | bool | `true` | Prevent accidental table deletion |
| `replica_regions` | array | `[]` | Regions for global table replicas |

### Named GSIs

```json
{
  "global_secondary_indexes": [
    {
      "index_name": "by-status",
      "partition_key": { "name": "status", "type": "S" },
      "sort_key": { "name": "created_at", "type": "N" },
      "projection": "ALL"
    },
    {
      "index_name": "by-tenant",
      "partition_key": { "name": "tenant_id", "type": "S" },
      "projection": "KEYS_ONLY"
    }
  ]
}
```

| GSI Field | Type | Description |
|-----------|------|-------------|
| `index_name` | string | **Required.** GSI name |
| `partition_key` | object | `{ "name": "...", "type": "S\|N\|B" }` |
| `sort_key` | object? | Optional sort key |
| `projection` | string | `ALL`, `KEYS_ONLY`, or `INCLUDE` |
| `non_key_attributes` | array? | For `INCLUDE` projection |

---

## `bucket_stack`

S3 bucket — create new or import existing.

```json
{
  "name": "{{WORKLOAD_NAME}}-{{DEPLOYMENT_NAMESPACE}}-s3-workload-bucket",
  "description": "Primary workload S3 bucket",
  "module": "bucket_stack",
  "enabled": true,
  "ssm": {
    "auto_export": true,
    "namespace": "my-workload/{{DEPLOYMENT_NAMESPACE}}"
  },
  "bucket": {
    "name": "{{S3_WORKLOAD_BUCKET_NAME}}",
    "use_existing": "{{S3_WORKLOAD_USE_EXISTING}}",
    "versioned": true,
    "encryption": "s3_managed",
    "enforce_ssl": true,
    "auto_delete_objects": false,
    "removal_policy": "retain",
    "enable_event_bridge": false,
    "lifecycle_rules": [
      {
        "expiration_days": 90,
        "prefix": "tmp/"
      }
    ]
  }
}
```

Auto-exports (when `auto_export: true`): `bucket_name`, `bucket_arn`

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `name` | string | — | **Required.** Bucket name (3–63 chars, lowercase, no consecutive dots) |
| `use_existing` | bool | `false` | Import existing bucket. The legacy `exists` key is removed. |
| `versioned` | bool | `true` | Enable versioning |
| `encryption` | string | `s3_managed` | `s3_managed`, `kms_managed`, or `kms` |
| `enforce_ssl` | bool | `true` | Require HTTPS |
| `auto_delete_objects` | bool | `false` | Auto-delete on stack removal |
| `removal_policy` | string | `retain` | `retain`, `retain_except_on_create`, `destroy`, or `snapshot`. `retain_except_on_create` keeps the bucket like `retain`, except when the stack's first create fails: then CloudFormation deletes it instead of leaving an orphaned bucket whose name blocks the next deploy |
| `enable_event_bridge` | bool | `false` | Send events to EventBridge |
| `lifecycle_rules` | array | `[]` | S3 lifecycle rules |
| `public_read_access` | bool | `false` | Public read access |
| `block_public_access` | string | `block_all` | `block_all`, `block_acls`, `disabled` |

---

## `lambda_stack`

Lambda functions with Docker image, Dockerfile, or code asset packaging.

```json
{
  "name": "{{WORKLOAD_NAME}}-{{DEPLOYMENT_NAMESPACE}}-lambda-app-settings",
  "description": "Lambda functions for application settings API",
  "module": "lambda_stack",
  "enabled": true,
  "auto_name": true,
  "depends_on": [],
  "additional_permissions": [
    { "dynamodb": "read", "table": "{{DYNAMODB_AUDIT_TABLE_NAME}}" },
    { "dynamodb": "write", "table": "{{DYNAMODB_AUDIT_TABLE_NAME}}" }
  ],
  "additional_environment_variables": [
    { "name": "DYNAMODB_AUDIT_TABLE_NAME", "value": "{{DYNAMODB_AUDIT_TABLE_NAME}}" }
  ],
  "ssm": {
    "auto_export": true,
    "namespace": "my-workload/{{DEPLOYMENT_NAMESPACE}}"
  },
  "resources": [
    {
      "name": "app-configurations",
      "description": "application settings api",
      "docker": { "image": true },
      "ecr": {
        "name": "my-org/my-service",
        "use_existing": true,
        "region": "us-east-1",
        "account": "111111111111"
      },
      "image_config": {
        "command": ["my_module.handler.lambda_handler"]
      },
      "environment_variables": [
        { "name": "ENVIRONMENT" },
        { "name": "API_VERSION", "value": "1.0" }
      ],
      "permissions": [
        { "dynamodb": "read", "table": "{{DYNAMODB_APP_TABLE_NAME}}" },
        "parameter_store_read"
      ]
    }
  ]
}
```

Auto-exports (when `auto_export: true`): `arn`, `function-name` per function

Lambda function names are validated: 1–64 chars, alphanumeric + hyphens + underscores.

### Stack-Level Properties

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `auto_name` | bool | `true` | When `true`, CDK generates function names from the construct path. Set to `false` to use the explicit `name` from each resource. |
| `additional_permissions` | array | `[]` | Permissions merged into every resource in this stack. Resource-level permissions take precedence (duplicates are skipped). |
| `additional_environment_variables` | array | `[]` | Environment variables merged into every resource. Resource-level vars with the same `name` take precedence. |

### Permission conditions (opt-in)

A structured permission can carry an IAM `conditions` block. The new S3 `list` action grants `s3:ListBucket`
on the bucket only, so a `s3:prefix` condition can limit what the function may list:

```json
{
  "s3": "list",
  "bucket": "{{S3_WORKLOAD_BUCKET_NAME}}",
  "conditions": { "StringLike": { "s3:prefix": ["sites/*/public/*", "uploads/*", "_preview/*"] } }
}
```

`conditions` is `{operator: {condition_key: value or [values]}}` and works with any structured or inline
permission. Without it nothing changes. A conditional grant gets its own statement id.

### Log retention

Each function's log group keeps logs for 30 days. Change it per function with `log_retention_days`, or for a
whole deployment with `lambda_log_retention_days` in the deployment config. The function setting wins. Values
must be ones CloudWatch Logs supports (1, 3, 5, 7, 14, 30, 60, 90, 120, 150, 180, 365, 400, 545, 731, 1096, 1827,
2192, 2557, 2922, 3288, 3653); anything else raises a `ValueError`.

```json
{ "name": "publish-site", "log_retention_days": 90 }
```

### `skip_stack_defaults`

Any resource can opt out of stack-level merging by setting `skip_stack_defaults: true`:

```json
{
  "name": "special-function",
  "skip_stack_defaults": true,
  "permissions": [ "parameter_store_read" ],
  "environment_variables": [ { "name": "ENVIRONMENT" } ]
}
```

This resource will not receive `additional_permissions` or `additional_environment_variables` from the stack.

### Directory-Based Resource Inheritance

When a stack has many resources, split each into its own `.json` file in a directory and use `__inherits__` to load them all:

```json
{
  "name": "{{WORKLOAD_NAME}}-{{DEPLOYMENT_NAMESPACE}}-lambda-file-system",
  "module": "lambda_stack",
  "additional_permissions": [
    { "dynamodb": "read", "table": "{{DYNAMODB_AUDIT_TABLE_NAME}}" },
    { "dynamodb": "write", "table": "{{DYNAMODB_AUDIT_TABLE_NAME}}" }
  ],
  "additional_environment_variables": [
    { "name": "DYNAMODB_AUDIT_TABLE_NAME", "value": "{{DYNAMODB_AUDIT_TABLE_NAME}}" }
  ],
  "resources": {
    "__inherits__": "./configs/stacks/lambdas/resources/file-system"
  }
}
```

When `__inherits__` points to a directory, every `.json` file in that directory is loaded and collected into an array. The directory structure looks like:

```
configs/stacks/lambdas/resources/file-system/
├── file-system-archive.json
├── file-system-download-url.json
├── file-system-get-file.json
├── file-system-upload-url.json
└── ...
```

Each file defines a single resource object (no wrapping array needed):

```json
{
  "name": "file-system-archive",
  "docker": { "image": true },
  "ecr": { "name": "my-org/my-service", "use_existing": true, "region": "us-east-1", "account": "111111111111" },
  "image_config": { "command": ["my_module.handlers.archive.lambda_handler"] },
  "memory_size": 256,
  "timeout": 30,
  "permissions": [
    { "dynamodb": "read", "table": "{{DYNAMODB_APP_TABLE_NAME}}" }
  ],
  "environment_variables": [
    { "name": "ENVIRONMENT", "value": "{{ENVIRONMENT}}" }
  ]
}
```

Stack-level `additional_permissions` and `additional_environment_variables` are merged into each loaded resource (unless `skip_stack_defaults` is set).

### Lambda Packaging Modes

**Docker image** (from ECR):
```json
{
  "docker": { "image": true },
  "ecr": { "name": "my-repo", "use_existing": true, "region": "us-east-1", "account": "111111111111" },
  "image_config": { "command": ["module.handler"] }
}
```

**Dockerfile** (build from source):
```json
{
  "docker": { "file": true, "path": "./docker", "file_name": "Dockerfile" }
}
```

**Code asset** (zip):
```json
{
  "code_asset": { "path": "./lambda_code", "handler": "index.handler", "runtime": "python3.12" }
}
```

### SQS Integration

```json
{
  "name": "my-worker",
  "sqs": {
    "consumer": {
      "queue_name": "work-queue",
      "batch_size": 10
    },
    "producer": {
      "queue_name": "output-queue"
    },
    "dlq_consumer": {
      "queue_name": "work-queue-dlq"
    }
  }
}
```

### EventBridge Triggers

```json
{
  "event_bridge": {
    "rules": [
      {
        "name": "daily-trigger",
        "schedule": "rate(1 day)"
      },
      {
        "name": "pattern-trigger",
        "event_pattern": {
          "source": ["my.source"],
          "detail-type": ["MyEvent"]
        }
      }
    ]
  }
}
```

### S3 Triggers

```json
{
  "s3_trigger": {
    "bucket_name": "{{S3_UPLOAD_BUCKET_NAME}}",
    "events": ["s3:ObjectCreated:*"],
    "prefix": "uploads/"
  }
}
```

### Resource Policies

```json
{
  "resource_policies": [
    {
      "principal": "apigateway.amazonaws.com",
      "actions": ["lambda:InvokeFunction"]
    }
  ]
}
```

### Shared Layers

To use a layer from `lambda_layer_stack`, reference it with `ssm_layer_arns`. Give the function no `requirements.txt` of its own. CloudFormation reads the ARN at deploy time.

```json
{
  "name": "my-function",
  "include_power_tools_layer": false,
  "ssm_layer_arns": [
    { "name": "dependencies", "ssm_path": "/my-app/dev/lambda-layers/dependencies/arn" }
  ]
}
```

If the layer installs `aws-lambda-powertools`, set `include_power_tools_layer` to `false`. Otherwise the public Powertools V2 layer is attached after it and overwrites its files.

---

## `lambda_layer_stack`

Builds Lambda layers from requirements files. Many functions that share dependencies can reference one layer instead of each vendoring a copy. Function packages stay small, and so does `cdk.out`. With CDK Pipelines, the whole `cdk.out` is the input artifact for every CloudFormation action, and those actions accept at most 256 MB.

```json
{
  "name": "{{WORKLOAD_NAME}}-{{DEPLOYMENT_NAMESPACE}}-lambda-layers",
  "module": "lambda_layer_stack",
  "ssm": { "namespace": "{{WORKLOAD_NAME}}/{{DEPLOYMENT_NAMESPACE}}/lambda-layers" },
  "lambda_layers": [
    {
      "name": "dependencies",
      "description": "Packages shared by the API functions",
      "requirements_file": "./src/layers/dependencies/requirements.txt",
      "runtime": "python3.12",
      "architecture": "x86_64"
    }
  ]
}
```

| Property | Type | Description |
|---|---|---|
| `lambda_layers[].name` | string | Layer name, also the SSM path segment |
| `lambda_layers[].requirements_file` | string | Requirements file (absolute, or relative to the workload paths) |
| `lambda_layers[].runtime` | string | Default `python3.12`. Sets the pip target and the compatible runtime |
| `lambda_layers[].architecture` | string | `x86_64` (default) or `arm64`. Sets the pip platform (manylinux) |
| `lambda_layers[].exclude_packages` | array | Pruned after install. Default `["boto3", "botocore"]`; `[]` keeps everything |
| `lambda_layers[].removal_policy` | string | `retain` (default) or `destroy` for replaced layer versions |

- Each version ARN is written to `/{ssm.namespace}/{name}/arn`. Without a namespace, the path is `/{workload}/{environment}/lambda-layers/{name}/arn`.
- Deploy this stack in a stage before the functions that use it.
- Bytecode and `python/bin` are left out of the asset, so the same packages give the same asset hash. A new layer version is published only when the installed packages change.
- Replaced versions are retained by default. In a pipeline, the function stacks deploy later, and until then they still reference the previous version (also for a rollback). Retained versions count toward the account's Lambda code storage, so delete old ones from time to time.

---

## `api_gateway_stack`

REST or HTTP API Gateway with Lambda integration.

```json
{
  "name": "{{WORKLOAD_NAME}}-{{DEPLOYMENT_NAMESPACE}}-api-gateway-primary",
  "description": "Primary REST API Gateway",
  "module": "api_gateway_stack",
  "enabled": true,
  "depends_on": ["lambda-app-settings"],
  "ssm": {
    "imports": {
      "namespace": "my-workload/{{DEPLOYMENT_NAMESPACE}}"
    }
  },
  "api_gateway": {
    "name": "agw-primary",
    "api_type": "REST",
    "description": "Primary API Gateway",
    "deploy_options": {
      "stage_name": "api",
      "logging_level": "INFO",
      "data_trace_enabled": false,
      "tracing_enabled": true,
      "metrics_enabled": true
    },
    "custom_domain": {
      "domain_name": "{{API_DNS_RECORD}}",
      "hosted_zone_id": "{{HOSTED_ZONE_ID}}",
      "hosted_zone_name": "{{HOSTED_ZONE_NAME}}",
      "certificate_arn": "{{SSL_CERT_ARN}}"
    },
    "cognito": {
      "user_pool_ssm_path": "/my-workload/dev/cognito/primary/user-pool-id"
    },
    "routes": [
      {
        "path": "/app/configuration",
        "method": "GET",
        "lambda_name": "app-configurations",
        "skip_authorizer": true
      },
      {
        "path": "/v3/validations/trigger",
        "method": "POST",
        "lambda_name": "validation-trigger"
      },
      {
        "path": "/external/callback",
        "method": "POST",
        "lambda_arn_ssm_path": "/my-workload/dev/lambda/callback-handler/arn"
      }
    ],
    "cors": {
      "allow_origins": ["*"],
      "allow_methods": ["GET", "POST", "PUT", "DELETE", "OPTIONS"],
      "allow_headers": ["Content-Type", "Authorization"]
    }
  }
}
```

> SSM imports are now at the top-level `ssm` block, not inside `api_gateway.ssm`.

| Field | Type | Description |
|-------|------|-------------|
| `api_type` | string | `REST` or `HTTP` |
| `cognito.user_pool_ssm_path` | string | SSM path to Cognito user pool ID for authorizer |
| `routes[].lambda_name` | string | Lambda name (resolved via `ssm.imports.namespace`) |
| `routes[].lambda_arn_ssm_path` | string | Direct SSM path to Lambda ARN (alternative to `lambda_name`) |
| `routes[].skip_authorizer` | bool | Skip Cognito auth for this route |

---

## `sqs_stack`

SQS queues with DLQ, CloudWatch alarms, and auto-discovery from Lambda configs.

```json
{
  "name": "{{WORKLOAD_NAME}}-{{DEPLOYMENT_NAMESPACE}}-sqs-consumer-queues",
  "description": "SQS queues for workflow consumers",
  "module": "sqs_stack",
  "enabled": true,
  "ssm": {
    "auto_export": true,
    "namespace": "my-workload/{{DEPLOYMENT_NAMESPACE}}"
  },
  "lambda_config_paths": [
    "./configs/stacks/lambda-workflow-sqs-handler.json",
    "./configs/stacks/lambda-validations.json"
  ],
  "sqs": {
    "queues": [
      {
        "name": "my-queue",
        "visibility_timeout": 300,
        "dlq": {
          "max_receive_count": 3
        },
        "alarms": {
          "queue_depth_threshold": 100
        }
      }
    ]
  }
}
```

Auto-exports (when `auto_export: true`): `arn`, `url`

| Field | Type | Description |
|-------|------|-------------|
| `lambda_config_paths` | array | Paths to Lambda stack configs — SQS auto-discovers consumer queues from these |
| `sqs.queues` | array | Explicit queue definitions (can be empty if using auto-discovery) |

Each DLQ gets a CloudWatch alarm named `<dlq-name>-messages` (one or more visible messages, no actions). Turn it
off when another stack owns the DLQ alarm, for example a `monitoring_stack` `sqs_dlq` preset that notifies a topic:
`"dead_letter_queue": {"alarm": false}` in a standalone queue config, or `"dlq_alarm": false` on an inline queue.
The default is on.

A DLQ keeps messages for `message_retention_period_days` from its `dead_letter_queue` object (inline:
`dlq_message_retention_period_days`), 1 to 14 days. Unset means 14 days, the SQS maximum.

### `lambda_config_paths` — Auto-Discovery

When `lambda_config_paths` is set, consumer queues are resolved at config load time (during `CdkConfig` resolution), not at CDK runtime. The resolver:

1. Scans all lambda stacks in the deployment for `sqs.queues` entries with `type: "consumer"`
2. Extracts the queue definitions (name, visibility timeout, etc.)
3. Appends them to the SQS stack's `sqs.queues` array (skipping duplicates)

By the time any stack's `build()` method runs, the queues are already plain resolved data in the config.

```json
{
  "name": "{{WORKLOAD_NAME}}-{{DEPLOYMENT_NAMESPACE}}-sqs-consumer-queues",
  "module": "sqs_stack",
  "lambda_config_paths": [
    "./configs/stacks/lambdas/lambda-workflow-sqs-handler.json",
    "./configs/stacks/lambdas/lambda-workflow-app.json",
    "./configs/stacks/lambdas/lambda-validations.json"
  ],
  "sqs": {
    "queues": []
  }
}
```

The `sqs.queues` array starts empty and is populated during config resolution. The post-build snapshot at `.dynamic/config.json` reflects the fully merged state.

---

## `cognito_stack`

Cognito user pool — create new or import existing.

```json
{
  "name": "{{WORKLOAD_NAME}}-{{DEPLOYMENT_NAMESPACE}}-cognito-primary",
  "description": "Primary Cognito user pool",
  "module": "cognito_stack",
  "enabled": true,
  "ssm": {
    "auto_export": true,
    "namespace": "my-workload/{{DEPLOYMENT_NAMESPACE}}"
  },
  "cognito": {
    "user_pool_id": "{{COGNITO_PRIMARY_USER_POOL_ID}}",
    "use_existing": true,
    "custom_attributes": [
      { "name": "tenant_id", "type": "String" },
      { "name": "role", "type": "String" }
    ]
  }
}
```

Auto-exports (when `auto_export: true`): `user-pool-id`

| Field | Type | Description |
|-------|------|-------------|
| `user_pool_id` | string? | Existing user pool ID (when `use_existing: true`) |
| `use_existing` | bool | Import existing pool vs create new |
| `custom_attributes` | array? | Custom user attributes |

---

## `route53_stack`

Route53 hosted zone and DNS records.

```json
{
  "name": "{{WORKLOAD_NAME}}-{{DEPLOYMENT_NAMESPACE}}-route53",
  "description": "Route53 hosted zone",
  "module": "route53_stack",
  "enabled": true,
  "ssm": {
    "auto_export": true,
    "namespace": "my-workload/{{DEPLOYMENT_NAMESPACE}}"
  },
  "route53": {
    "hosted_zone_id": "{{HOSTED_ZONE_ID}}",
    "hosted_zone_name": "{{HOSTED_ZONE_NAME}}",
    "use_existing": true
  }
}
```

Auto-exports (when `auto_export: true`): `hosted-zone-id`

| Field | Type | Description |
|-------|------|-------------|
| `hosted_zone_id` | string | Zone ID (for import) |
| `hosted_zone_name` | string | Zone domain name |
| `use_existing` | bool | Import existing zone vs create new |

---

## `ecr_stack`

ECR repositories.

```json
{
  "name": "{{WORKLOAD_NAME}}-{{DEPLOYMENT_NAMESPACE}}-ecr-repos",
  "module": "ecr_stack",
  "enabled": true,
  "resources": [
    {
      "name": "my-org/my-service",
      "use_existing": true,
      "auto_delete_untagged_images": true
    }
  ]
}
```

| Field | Type | Description |
|-------|------|-------------|
| `name` | string | **Required.** Repository name |
| `use_existing` | bool | Import existing repo |
| `auto_delete_untagged_images` | bool | Lifecycle policy to clean untagged images |

Also registered as `ecr_library_module`.

---

## `step_function_stack`

Step Functions state machine.

```json
{
  "name": "{{WORKLOAD_NAME}}-{{DEPLOYMENT_NAMESPACE}}-my-workflow",
  "module": "step_function_stack",
  "enabled": true,
  "step_function": {
    "name": "my-state-machine",
    "definition_file": "./state-machines/workflow.asl.json"
  }
}
```

The definition file supports `{{LAMBDA_ARN:function-name}}` placeholders that resolve Lambda ARNs from SSM at synth time.

---

## `monitoring_stack`

CloudWatch dashboard with SNS topics and log metric filters.

```json
{
  "name": "{{WORKLOAD_NAME}}-{{DEPLOYMENT_NAMESPACE}}-cloudwatch-dashboard",
  "description": "CloudWatch monitoring dashboard",
  "module": "monitoring_stack",
  "enabled": true,
  "depends_on": ["lambda-primary"],
  "ssm": {
    "imports": {
      "namespace": "my-workload/{{DEPLOYMENT_NAMESPACE}}"
    }
  },
  "monitoring": {
    "dashboard_name": "{{WORKLOAD_NAME}}-{{ENVIRONMENT}}-dashboard"
  }
}
```

> SSM imports are now at the top-level `ssm` block, not inside `monitoring.ssm`.

### Alarms and notifications (opt-in)

`monitoring.sns_topics` creates topics. A topic can set `email_from_env`, the name of an environment variable
that holds an address. The email subscription is added only when the variable is set at synth.
`monitoring.alarm_presets` creates ready-made alarms. Each preset names its target directly or through SSM
(`<key>_ssm`, resolved at deploy time with a CloudFormation dynamic reference, never looked up during synth).

```json
"monitoring": {
  "sns_topics": [{ "name": "my-app-dev-alerts", "email_from_env": "ALARM_EMAIL" }],
  "alarm_presets": [
    { "type": "sqs_dlq", "name": "site-deletion-dlq", "queue_name_ssm": "/my-app/dev/sqs/site-deletion-dlq/name",
      "actions": ["my-app-dev-alerts"] },
    { "type": "lambda_errors", "name": "publish-errors", "function_name": "my-app-dev-publish-site",
      "actions": ["my-app-dev-alerts"] },
    { "type": "api_5xx", "name": "api-5xx", "api_name": "my-app-dev-api", "stage": "prod",
      "actions": [{ "ssm": "/my-app/dev/sns/alerts/arn" }] },
    { "type": "cloudfront_5xx", "name": "sites-5xx", "distribution_id_ssm": "/my-app/dev/sites-hosting/distribution-id",
      "threshold": 5, "actions": ["my-app-dev-alerts"] }
  ]
}
```

| Type | Target key | Metric | Default threshold |
|------|-----------|--------|-------------------|
| `sqs_dlq` | `queue_name` | `AWS/SQS ApproximateNumberOfMessagesVisible` (Maximum, 60 s) | `> 0` |
| `lambda_errors` | `function_name` | `AWS/Lambda Errors` (Sum, 300 s) | `> 0` |
| `api_5xx` | `api_name`, optional `stage` | `AWS/ApiGateway 5XXError` (Sum, 300 s) | `> 0` |
| `cloudfront_5xx` | `distribution_id` | `AWS/CloudFront 5xxErrorRate` (Average, 300 s) | `> 5` |
| `lambda_duration` | `function_name` (or `function_name_ssm`), optional `statistic` (default `p95`) | `AWS/Lambda Duration` (300 s, milliseconds) | `> 3000` |
| `dynamodb_system_errors` | `table_name` (or `table_name_ssm`), optional `operations` | `AWS/DynamoDB SystemErrors`, summed over the table's operations (Sum, 300 s) | `> 0` |
| `dynamodb_throttled_requests` | `table_name` (or `table_name_ssm`), optional `operations` | `AWS/DynamoDB ThrottledRequests`, summed over the table's operations (Sum, 300 s) | `> 0` |

DynamoDB publishes `SystemErrors` and `ThrottledRequests` only on the `TableName` plus `Operation` dimension pair, so an
alarm on `TableName` alone never gets data. The two `dynamodb_*` presets make one alarm with the metric-math expression
`SUM(METRICS())` over one `Sum` metric per operation. `operations` defaults to `GetItem`, `PutItem`, `UpdateItem`,
`DeleteItem`, `Query`, `Scan`, `BatchGetItem`, `BatchWriteItem`, `TransactGetItems`, `TransactWriteItems`; a list of more
than 10 raises a `ValueError` (CloudWatch allows 10 metrics per alarm).

Any preset also accepts `description`, `threshold`, `period`, `evaluation_periods`, `treat_missing_data` and
`ok_actions`. `actions` entries are topic names created by this stack, or `{"ssm": "<parameter>"}` for an existing
topic ARN. CloudFront metrics exist only in `us-east-1`, so deploy a stack that uses `cloudfront_5xx` there.
Dashboard widgets (`graph`, `number`) take a dimension value written as `"{{ssm:/path}}"`. It becomes a CloudFormation
dynamic reference to that SSM parameter, resolved at deploy time (no lookup during synth), for example
`"dimensions": {"DistributionId": "{{ssm:/my-app/dev/sites-hosting/distribution-id}}", "Region": "Global"}`.
An `alarm` widget lists `alarm_names`: one name gives the alarm's graph, several give an alarm status grid.
Alarms created this way are named by `name`; the plain `monitoring.alarms` list is unchanged.

`sqs_stack` already gives every DLQ an alarm named `<dlq-name>-messages`, with no actions. If an `sqs_dlq` preset
uses that same name, CloudFormation fails with "already exists in stack". Either pick another preset `name`, or
(better, so there is one alarm per DLQ) turn the built-in one off on the queue: `"dead_letter_queue": {"alarm": false}`.

The monitoring stack reads Lambda ARNs from SSM (via namespace imports) to build dashboard widgets automatically.

---

## `lambda_deploy_role_stack`

Cross-account IAM role for Lambda image deployment. See [full documentation](./lambda-deploy-role.md).

Creates an IAM role in the target account that allows the DevOps pipeline to discover and update Lambda function images.

```json
{
  "name": "{{WORKLOAD_NAME}}-{{DEPLOYMENT_NAMESPACE}}-iam-lambda-deploy-role",
  "description": "IAM role for cross-account Lambda image deployment",
  "module": "lambda_deploy_role_stack",
  "enabled": true,
  "phase": "persistent",
  "ssm": {
    "auto_export": true,
    "namespace": "{{WORKLOAD_NAME}}/{{DEPLOYMENT_NAMESPACE}}/iam/lambda-deploy-role"
  },
  "lambda_deploy_role": {
    "role_name": "DevOpsLambdaDeployRole",
    "devops_account": "{{DEVOPS_AWS_ACCOUNT}}",
    "ssm_resource_prefix": "*",
    "lambda_resource_prefix": "*"
  }
}
```

Auto-exports (when `auto_export: true`): `role_arn`, `role_name`

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `role_name` | string | `DevOpsLambdaDeployRole` | IAM role name |
| `devops_account` | string | — | **Required.** DevOps/pipeline account ID |
| `ssm_resource_prefix` | string | `*` | SSM path prefix to scope read access |
| `lambda_resource_prefix` | string | `*` | Lambda function name prefix to scope update access |

---

## `static_website_stack` (CloudFront options)

S3 bucket plus a CloudFront distribution (origin access control), with optional DNS and
certificate. Also registered as `cdn_stack` and `website_library_module`. The `cloudfront`
block controls the distribution:

```json
{
  "name": "{{WORKLOAD_NAME}}-{{DEPLOYMENT_NAMESPACE}}-site-cdn",
  "module": "static_website_stack",
  "bucket": { "create": true, "name": "{{SITE_BUCKET_NAME}}" },
  "cloudfront": {
    "origin_path": "public",
    "enable_url_rewrite": true,
    "restrict_to_known_hosts": true,
    "invalidate_on_deploy": false,
    "error_responses": [
      { "http_status": 403, "response_page_path": "/404.html", "response_http_status": 404, "ttl": 60 }
    ],
    "response_headers_policy": "SecurityHeaders"
  },
  "dns":  { "hosted_zone_id": "{{HOSTED_ZONE_ID}}", "hosted_zone_name": "{{HOSTED_ZONE_NAME}}", "aliases": ["www.example.com"] },
  "cert": { "domain_name": "www.example.com" }
}
```

| `cloudfront` field | Description |
|--------------------|-------------|
| `origin_path` | Serve only this folder of the bucket (`"public"` serves `bucket/public/*`; the rest of the bucket is not reachable through the CDN). Cannot be combined with versioned asset deployment, which sets the folder itself. |
| `enable_url_rewrite` | Rewrites `/about` and `/about/` to `/about/index.html` (viewer-request function). |
| `restrict_to_known_hosts` | Only answers requests for the configured `dns.aliases`. |
| `invalidate_on_deploy` | Invalidate the distribution when assets are deployed by this stack. |
| `error_responses` | Custom error pages. |
| `response_headers_policy` | A managed policy name, or a custom CORS policy. |

### Deploying a single-page app with its runtime config

`assets` uploads a built site (`path`, relative to the project) with the stack. For a single-page app that
reads a config file when it starts, `assets.runtime_config` writes that file at deploy time, with values from
SSM. CloudFormation resolves the values when the stack is deployed (never during synth), so an address
another stack exports, such as an API URL, can be used once that stack is deployed. A copy of the file in the
build output is left out, so the generated one is the one served.

```json
"assets": {
  "path": "../admin/dist",
  "enable_versioning": false,
  "runtime_config": {
    "file": "config.json",
    "values": { "mode": "remote" },
    "ssm_values": { "apiBaseUrl": "/{{WORKLOAD_NAME}}/{{ENVIRONMENT}}/api/api_url" }
  }
},
"cloudfront": {
  "invalidate_on_deploy": true,
  "error_responses": [
    { "http_status": 403, "response_page_path": "/index.html", "response_http_status": 200, "ttl": 0 },
    { "http_status": 404, "response_page_path": "/index.html", "response_http_status": 200, "ttl": 0 }
  ]
}
```

| `assets.runtime_config` field | Description |
|-------------------------------|-------------|
| `file` | The file name inside the site. Default `config.json`. |
| `values` | Written as given. |
| `ssm_values` | `key: SSM parameter name`. Each parameter must exist when the stack is deployed. |

---

## `multi_tenant_site_hosting`

Shared hosting for many sites. One private bucket holds every site, each in its own folder. One
CloudFront multi-tenant distribution serves them all. The application creates one distribution tenant
per site at run time. This module creates no tenants.

The stack must be deployed in `us-east-1`, because CloudFront certificates must be there. Any other region
raises a `ValueError`.

```json
{
  "name": "{{WORKLOAD_NAME}}-{{ENVIRONMENT}}-sites-hosting",
  "module": "multi_tenant_site_hosting",
  "bucket": {
    "name": "{{WORKLOAD_NAME}}-{{ENVIRONMENT}}-sites",
    "removal_policy": "retain_except_on_create",
    "cors_rules": [
      { "allowed_methods": ["PUT"], "allowed_origins": ["https://admin.example.com"], "allowed_headers": ["*"] }
    ],
    "lifecycle_rules": [
      { "id": "uploads", "prefix": "uploads/", "expiration_days": 1 },
      { "id": "preview", "prefix": "_preview/", "expiration_days": 8 }
    ]
  },
  "sites_domain": "sites.dev.example.com",
  "dns": { "hosted_zone_id": "{{HOSTED_ZONE_ID}}", "hosted_zone_name": "{{HOSTED_ZONE_NAME}}" },
  "distribution": {
    "comment": "Shared hosting for published sites",
    "origin_path_template": "/sites/{{siteId}}/public",
    "tenant_parameter": "siteId",
    "default_root_object": "index.html",
    "enable_url_rewrite": true,
    "response_headers_policy": "SecurityHeaders",
    "redirect_store": true,
    "custom_error_responses": { "page_path": "/404.html", "response_code": 404, "error_caching_min_ttl": 60 }
  },
  "ssm": {
    "exports": {
      "distribution_id": "/my-app/dev/sites-hosting/distribution-id",
      "connection_group_id": "/my-app/dev/sites-hosting/connection-group-id",
      "routing_endpoint": "/my-app/dev/sites-hosting/routing-endpoint",
      "sites_domain": "/my-app/dev/sites-hosting/sites-domain",
      "bucket_name": "/my-app/dev/sites-hosting/bucket-name",
      "redirect_store_arn": "/my-app/dev/sites-hosting/redirect-store-arn"
    }
  }
}
```

| Field | Required | Description |
|-------|----------|-------------|
| `bucket` | yes | Same fields as `bucket_stack` (`name`, `removal_policy`, `cors_rules`, `lifecycle_rules`). The bucket is private, blocks public access and requires SSL. |
| `sites_domain` | yes | The domain under which each site gets a default address, for example `my-site.sites.dev.example.com`. |
| `dns.hosted_zone_id`, `dns.hosted_zone_name` | yes | The hosted zone that holds `sites_domain`. |
| `distribution.origin_path_template` | no | Default `/sites/{{<tenant_parameter>}}/public`. The `{{siteId}}` part is filled in by each tenant. |
| `distribution.tenant_parameter` | no | Name of the one required tenant parameter. Default `siteId`. |
| `distribution.default_root_object` | no | Default `index.html`. |
| `distribution.enable_url_rewrite` | no | Default `true`. Maps `/about` and `/about/` to `/about/index.html`. |
| `distribution.response_headers_policy` | no | `SecurityHeaders` (default), empty for none, or an object that creates a custom policy (below). Other names raise a `ValueError`. |
| `distribution.redirect_store` | no | Default `false`. Creates a CloudFront KeyValueStore. The viewer-request function looks up the request host there and, if there is an entry, answers with a 301 redirect to the stored host. |
| `distribution.path_redirects` | no | Default `false`; needs `redirect_store: true` (a `ValueError` otherwise). The viewer-request function also looks up `p\|<host><path>` in the KeyValueStore. The value is `<status>\|<target>`: status 301, 302, 307 or 308, target a path starting with `/` (not `//`, no backslash) or an `https://` URL. A hit answers with that status and a `Location` header (the request query string is added when the target has none). Host entries win over path entries. A bad or missing value serves the request normally. Paths over 200 characters and `/media/` paths are never looked up. Off leaves the function code unchanged. |
| `distribution.custom_error_responses` | no | Off unless set. Maps origin errors to an error page read from the tenant's origin path (`/sites/<id>/public/404.html`). Keys: `page_path` (default `/404.html`, must start with `/`), `response_code` (default `404`), `error_codes` (default `[403, 404]`), `error_caching_min_ttl` (seconds, default `60`). S3 answers 403 for a missing key when the origin access control cannot list the bucket, so both codes are mapped. |
| `ssm.exports` | no | `key: SSM parameter name`. Keys: `distribution_id`, `connection_group_id`, `routing_endpoint`, `sites_domain`, `bucket_name`, `redirect_store_arn`. An unknown key raises a `ValueError`. `redirect_store_arn` needs `redirect_store` to be `true`. |

#### Custom response headers policy

An object in `distribution.response_headers_policy` creates a policy in this stack and attaches it to the default
behavior. Keys: `name` (optional, CloudFormation generates one when omitted), `comment`, `security_headers`,
`custom_headers`, `cors`. The blocks have the same shape as in the generic `cloudfront.response_headers_policy`.
```json
"response_headers_policy": {
  "name": "my-app-dev-sites-headers",
  "security_headers": {
    "strict_transport_security": { "max_age_seconds": 31536000, "include_subdomains": true },
    "frame_options": { "value": "SAMEORIGIN" },
    "content_type_options": {},
    "referrer_policy": { "value": "strict-origin-when-cross-origin" },
    "content_security_policy": { "value": "default-src 'self'; report-uri /csp/report", "report_only": true }
  }
}
```
A `content_security_policy` with `report_only: true` is sent as `Content-Security-Policy-Report-Only`; without it, as
`Content-Security-Policy`. To send both, set the enforced one in `security_headers.content_security_policy` and add the
report-only one as `custom_headers: [{"header": "Content-Security-Policy-Report-Only", "value": "..."}]`. An object with
none of the three blocks, or an unknown key, raises a `ValueError`. The policy adds nothing to the distribution that
CloudFront refuses for multi-tenant distributions.

A missing `sites_domain`, `dns.hosted_zone_id` or `dns.hosted_zone_name` raises a `ValueError` that names the key.

### What it creates

- A private S3 bucket.
- An ACM certificate for `*.<sites_domain>`, validated by DNS in the hosted zone.
- A CloudFront connection group.
- An origin access control (S3, SigV4, always sign).
- A multi-tenant distribution (`ConnectionMode: tenant-only`) with one required tenant parameter, one S3 origin
  whose origin path holds the parameter, the wildcard certificate (SNI), and the response headers policy.
- A viewer-request function (clean URLs, and host redirects when `redirect_store` is on) and, when
  `redirect_store` is on, the KeyValueStore it reads.
- A bucket policy statement that lets `cloudfront.amazonaws.com` run `s3:GetObject` on `<bucket>/sites/*`,
  only for this distribution.
- A wildcard `CNAME` record `*.<sites_domain>` that points at the connection group's routing endpoint.
- The SSM parameters in `ssm.exports`.

Nothing is looked up in AWS during synth. Values that are known only at deploy time are CloudFormation
references.

### Bucket layout

Published files of a site live under `sites/<site id>/public/`. The origin path limits the CDN to that
folder. Keep temporary files outside `sites/`, for example `uploads/<site id>/` and `_preview/<site id>/`,
so S3 lifecycle rules can match a fixed prefix.

### Check before the first deploy

The bucket policy condition uses the ARN of the multi-tenant distribution:
`arn:aws:cloudfront::<account>:distribution/<distribution id>`. The CloudFront guide does not state the
`AWS:SourceArn` form for tenants. If the first tenant gets a 403 from S3, check which ARN CloudFront sends. Do
not widen the condition to `distribution/*` without a reason.

A disabled tenant may still be billed. Check the per-tenant price before launch.

### What the application does at run time

The application reads the exported distribution id and connection group id from SSM. For each site it:

1. Creates a distribution tenant on that distribution and connection group, with the `siteId` parameter set to
   the site id and the default address `<name>.<sites_domain>` as its domain.
2. Writes custom domains and their DNS records as the user adds them.
3. When `redirect_store` is on, writes one entry per non-primary host name (`host` to `primary host`) in the
   KeyValueStore. The `cloudfront-keyvaluestore` client signs with SigV4A, which needs `awscrt`.
   When `path_redirects` is on, also writes path entries: key `p|<host><path>` (host in lower case, path
   starting with `/`, no query string), value `<status>|<target>`. The function does one exact lookup, so write
   both the path with and without a trailing slash. Quotas to plan for: key 512 bytes, value 1 KB, 5 MB per
   store, 50 keys per update call, function code 10 KB.
4. Invalidates one tenant after a publish.

### IAM actions an application needs

Action names are from the AWS Service Authorization Reference.

| Purpose | Actions | Resource |
|---------|---------|----------|
| Create, change and remove tenants | `cloudfront:CreateDistributionTenant`, `cloudfront:UpdateDistributionTenant`, `cloudfront:DeleteDistributionTenant` | `arn:aws:cloudfront::<account>:distribution-tenant/*`, plus the distribution and the connection group for create and update |
| Read tenants | `cloudfront:GetDistributionTenant`, `cloudfront:GetDistributionTenantByDomain`, `cloudfront:ListDistributionTenants` | the same tenant ARN (list cannot be scoped below the account) |
| Refresh one tenant | `cloudfront:CreateInvalidationForDistributionTenant`, `cloudfront:GetInvalidationForDistributionTenant` | the tenant ARN |
| Read the connection group | `cloudfront:GetConnectionGroup` | `arn:aws:cloudfront::<account>:connection-group/<id>` |
| Redirect entries (control plane) | `cloudfront:DescribeKeyValueStore` | `arn:aws:cloudfront::<account>:key-value-store/<name>` |
| Redirect entries (data plane) | `cloudfront-keyvaluestore:DescribeKeyValueStore`, `cloudfront-keyvaluestore:GetKey`, `cloudfront-keyvaluestore:PutKey`, `cloudfront-keyvaluestore:DeleteKey`, `cloudfront-keyvaluestore:ListKeys` | the key-value-store ARN |
| Custom domain DNS records | `route53:ChangeResourceRecordSets`, `route53:ListResourceRecordSets` | `arn:aws:route53:::hostedzone/<zone id>` |
| Wait for a DNS change | `route53:GetChange` | `arn:aws:route53:::change/*` |
| Site files | `s3:GetObject`, `s3:PutObject`, `s3:DeleteObject` | `arn:aws:s3:::<bucket>/sites/*/public/*`, `arn:aws:s3:::<bucket>/uploads/*`, `arn:aws:s3:::<bucket>/_preview/*` |

`cdk-factory`'s structured `s3` permission rejects `*` inside a prefix, so grants like `sites/*/public/*` use
the generic permission form (`name`, `sid`, `actions`, `resources`).
