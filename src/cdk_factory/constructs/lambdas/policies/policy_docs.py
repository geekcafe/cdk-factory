"""
Geek Cafe, LLC
Maintainers: Eric Wilson
MIT License.  See Project Root for the license information.
"""

from typing import Any, Dict, List, Optional
import hashlib
import json
import os
import re

import cdk_nag
import aws_cdk
from aws_cdk import aws_iam as iam
from constructs import Construct
from cdk_factory.configurations.resources.resource_types import ResourceTypes
from cdk_factory.configurations.deployment import DeploymentConfig as Deployment
from cdk_factory.configurations.resources.lambda_function import (
    LambdaFunctionConfig,
)
from cdk_factory.stack_library.aws_lambdas.lambda_validation import (
    KNOWN_PERMISSION_STRINGS,
)


class ResourceResolver:
    """Flexible resource resolver that can load from environment variables or enhanced SSM parameters"""

    def __init__(
        self,
        scope: Construct,
        deployment: Deployment,
        lambda_config: LambdaFunctionConfig,
    ):
        self.scope = scope
        self.deployment = deployment
        self.lambda_config = lambda_config
        self._ssm_mixin = None

    def _get_ssm_mixin(self):
        """Get or create enhanced SSM parameter mixin"""
        if self._ssm_mixin is None:
            try:
                from cdk_factory.interfaces.standardized_ssm_mixin import (
                    StandardizedSsmMixin,
                )

                self._ssm_mixin = StandardizedSsmMixin()

                # Setup enhanced SSM integration if lambda config has SSM settings
                lambda_dict = getattr(self.lambda_config, "dictionary", {})
                ssm_config = lambda_dict.get("ssm", {})

                if ssm_config.get("enabled", False):
                    self._ssm_mixin.setup_ssm_integration(
                        scope=self.scope,
                        config=lambda_dict,
                        resource_type="lambda",
                        resource_name=self.lambda_config.name,
                    )
            except ImportError:
                # Enhanced SSM not available, will fall back to environment variables
                pass
        return self._ssm_mixin

    def get_table_name(self, table_identifier: str = "APP_TABLE_NAME") -> Optional[str]:
        """
        Get DynamoDB table name from multiple sources with fallback priority:
        1. Enhanced SSM parameter (if configured)
        2. Environment variable
        3. None (will raise error in calling method)
        """
        table_name = None

        # Try enhanced SSM parameter lookup first
        ssm_mixin = self._get_ssm_mixin()
        if ssm_mixin:
            try:
                # Try to auto-import table name from DynamoDB stack
                imported_values = ssm_mixin.auto_import_resources()
                table_name = imported_values.get("table_name")

                if table_name:
                    return table_name

            except Exception:
                # SSM lookup failed, continue to environment variable fallback
                pass

        # Fallback to environment variable
        table_name = os.getenv(table_identifier)

        return table_name

    def get_bucket_name(
        self, bucket_identifier: str = "WORKLOAD_BUCKET_NAME"
    ) -> Optional[str]:
        """
        Get an S3 bucket name from multiple sources with fallback priority:
        1. Enhanced SSM parameter (if configured)
        2. Environment variable (named by ``bucket_identifier``)
        3. None (caller decides how to handle an unresolved bucket)

        Mirrors :meth:`get_table_name` so the string-shorthand S3 permissions
        resolve their bucket the same deferred, credential-free way DynamoDB
        tables do. No live AWS calls are made during synth.
        """
        bucket_name = None

        # Try enhanced SSM parameter lookup first
        ssm_mixin = self._get_ssm_mixin()
        if ssm_mixin:
            try:
                imported_values = ssm_mixin.auto_import_resources()
                bucket_name = imported_values.get("bucket_name")
                if bucket_name:
                    return bucket_name
            except Exception:
                # SSM lookup failed, continue to environment variable fallback
                pass

        # Fallback to environment variable
        bucket_name = os.getenv(bucket_identifier)

        return bucket_name

    def get_aws_region(self) -> str:
        """Get AWS region from deployment config or environment"""
        region = self.deployment.region
        if region:
            return region
        return os.getenv("AWS_REGION", "*")

    def get_aws_account(self) -> str:
        """Get AWS account from deployment config or environment"""
        account = self.deployment.account
        if account:
            return account
        # not sure if the * is a good idea here or not
        return os.getenv("AWS_ACCOUNT", "*")


class PolicyDocuments:
    """Reusable Policy Statements"""

    def __init__(
        self,
        scope: Construct,
        role: iam.Role,
        lambda_config: LambdaFunctionConfig,
        deployment: Deployment,
    ) -> None:
        self.scope: Construct = scope
        self.role: iam.Role = role
        self.lambda_config: LambdaFunctionConfig = lambda_config
        self.deployment: Deployment = deployment
        self._resource_resolver = None

    def _make_sid_slug(
        self, resource_name: str, extra_strip: dict | None = None
    ) -> str:
        """Generate a unique, alphanumeric SID slug from a resource name.

        Uses a prefix + hash approach to guarantee uniqueness while maintaining
        readability.  Output is always alphanumeric and exactly 20 characters
        (12-char prefix + 8-char MD5 hex suffix).

        IAM requires SIDs to match [0-9A-Za-z]*, so all non-alphanumeric
        characters are stripped after applying extra_strip replacements.
        """
        cleaned = resource_name.replace("-", "").replace("_", "")
        if extra_strip:
            for char, replacement in extra_strip.items():
                cleaned = cleaned.replace(char, replacement)

        # Strip any remaining non-alphanumeric characters (e.g., *, /, .)
        # to satisfy IAM SID constraint [0-9A-Za-z]*
        cleaned = re.sub(r"[^0-9A-Za-z]", "", cleaned)

        hash_suffix = hashlib.md5(cleaned.encode()).hexdigest()[:8]
        prefix = cleaned[:12]
        return f"{prefix}{hash_suffix}"

    def default_lambda_policy_doc(self) -> iam.Policy:
        """Creates the default policy document"""
        statements: List[iam.PolicyStatement] = []
        # Custom Policy for the Lambda Role
        lambda_exec_policy_statements = iam.PolicyStatement(
            actions=[
                "logs:CreateLogGroup",
                "logs:CreateLogStream",
                "logs:PutLogEvents",
            ],
            resources=["arn:aws:logs:*:*:*"],
            effect=iam.Effect.ALLOW,
        )
        statements.append(lambda_exec_policy_statements)

        lambda_insights_statements = iam.PolicyStatement(
            actions=["cloudwatch:PutMetricData"],
            resources=["*"],
            effect=iam.Effect.ALLOW,
        )
        statements.append(lambda_insights_statements)

        lambda_xray_permissions = iam.PolicyStatement(
            sid="XrayPermissions",
            actions=["xray:PutTraceSegments", "xray:PutTelemetryRecords"],
            resources=["*"],
            effect=iam.Effect.ALLOW,
        )
        statements.append(lambda_xray_permissions)

        policy = iam.Policy(
            scope=self.scope,
            id=f"{self.deployment.build_resource_name(self.lambda_config.name)}-policy-doc",
            statements=statements,
        )

        cdk_nag.NagSuppressions.add_resource_suppressions(
            construct=policy,
            suppressions=[
                cdk_nag.NagPackSuppression(
                    id="AwsSolutions-IAM5",
                    reason="Not sure how to get rid of these errors",
                    applies_to=[
                        "Resource::arn:aws:logs:*:*:*",  # logging
                        "Resource::*",  # put metric
                    ],
                )
            ],
            apply_to_children=True,
        )

        return policy

    def generate_and_bind_lambda_policy_docs(self) -> None:
        """Generates and binds the necessary policy documents"""
        policy_doc: iam.Policy = self.default_lambda_policy_doc()
        policy_doc.attach_to_role(self.role)

        nag_exclusions = []

        if self.lambda_config.permissions:
            statements = []
            for permission in self.lambda_config.permissions:
                permission_details = self.get_permission_details(permission)
                if permission_details is None:
                    print(f"Permission set for {permission} not found")
                    raise ValueError(
                        f"Permission set for {permission} not found when attempting "
                        "to generate permissions."
                    )
                if not permission_details or "actions" not in permission_details:
                    # A KNOWN permission STRING must never silently vanish: if it
                    # validated but expanded to nothing, that is the exact
                    # 9d158d68 regression (validated-but-dropped IAM grant →
                    # runtime AccessDenied). Fail loudly. The intentional
                    # optional-feature skip below is ONLY for the structured DICT
                    # form with an empty table/bucket.
                    if (
                        isinstance(permission, str)
                        and permission in KNOWN_PERMISSION_STRINGS
                    ):
                        raise ValueError(
                            f"Permission '{permission}' is a known permission "
                            f"string but resolved to no IAM statement. It was "
                            f"validated and then silently dropped, which removes "
                            f"the grant and causes runtime AccessDenied. Ensure "
                            f"the backing resource (table/bucket) is resolvable at "
                            f"synth (set the appropriate *_NAME env var or SSM "
                            f"import), or use the structured dict form with an "
                            f"explicit resource name. If this string has no "
                            f"policy builder yet, add one in "
                            f"PolicyDocuments.get_permission_details()."
                        )
                    # Empty permission from a structured DICT (e.g., optional
                    # feature not configured — empty table/bucket) — skip quietly.
                    continue
                statement = iam.PolicyStatement(
                    sid=permission_details.get("sid"),
                    actions=permission_details["actions"],
                    resources=permission_details["resources"],
                    # todo: change this to add it dynamically, we may want to deny
                    effect=iam.Effect.ALLOW,
                    conditions=permission_details.get("conditions"),
                )

                statements.append(statement)
                if permission_details.get("nag"):
                    nag_exclusions.append(permission_details.get("nag"))

            if len(statements) > 0:
                policy = iam.Policy(
                    self.scope,
                    id=f"{self.deployment.build_resource_name(self.lambda_config.name)}-resources-policy-doc",
                    statements=statements,
                )

                policy.attach_to_role(self.role)

            if len(nag_exclusions) > 0:
                nag: dict | None = None
                for nag in nag_exclusions:
                    if nag is None:
                        continue

                    cdk_nag.NagSuppressions.add_resource_suppressions(
                        construct=policy,
                        suppressions=[
                            cdk_nag.NagPackSuppression(
                                id=nag["id"],
                                reason=nag["reason"],
                                applies_to=nag["resources"],
                            )
                        ],
                        apply_to_children=True,
                    )

        return None

    def _get_resource_resolver(self):
        """Get or create a resource resolver for flexible resource lookup"""
        if self._resource_resolver is None:
            self._resource_resolver = ResourceResolver(
                scope=self.scope,
                deployment=self.deployment,
                lambda_config=self.lambda_config,
            )
        return self._resource_resolver

    def _resolve_template_variables(self, path: str) -> str:
        """Resolve {{PLACEHOLDER}} template variables from os.environ.

        Supports: WORKLOAD_NAME, DEPLOYMENT_NAMESPACE, and any other
        environment variable set during CDK synth.

        Args:
            path: String potentially containing {{PLACEHOLDER}} patterns

        Returns:
            String with all matched placeholders replaced. Unresolved
            placeholders are left in place if the env var is not set.
        """

        def _replace_match(match):
            var_name = match.group(1)
            return os.environ.get(var_name, match.group(0))

        return re.sub(r"\{\{(\w+)\}\}", _replace_match, path)

    def _resolve_ssm_arn_permission(self, action: str, ssm_arn_path: str) -> dict:
        """Resolve a Lambda permission using an SSM parameter path.

        Uses CDK's StringParameter.value_for_string_parameter() to produce
        a CloudFormation dynamic reference ({{resolve:ssm:path}}) that gets
        resolved at deploy time. No live AWS calls during synth.

        Args:
            action: The Lambda action (e.g., "invoke")
            ssm_arn_path: SSM parameter path, may contain {{TEMPLATE_VARS}}

        Returns:
            Structured permission dict with SSM-resolved ARN token as resource

        Raises:
            ValueError: If ssm_arn_path is empty or doesn't start with /
        """
        # Resolve template variables
        resolved_path = self._resolve_template_variables(ssm_arn_path)

        # Validate the resolved path
        if not resolved_path:
            raise ValueError(
                f"SSM ARN path is empty after template variable resolution. "
                f"Original: '{ssm_arn_path}'"
            )

        if not resolved_path.startswith("/"):
            raise ValueError(
                f"SSM ARN path must be absolute (start with '/'). "
                f"Got: '{resolved_path}' (original: '{ssm_arn_path}')"
            )

        # Build the action details
        action_map = {
            "invoke": {
                "actions": ["lambda:InvokeFunction"],
                "sid": "LambdaInvoke",
                "description": "Lambda Invoke",
            },
        }

        if action not in action_map:
            raise ValueError(
                f"Unknown lambda action '{action}'. Valid: {list(action_map.keys())}"
            )

        details = action_map[action]
        path_slug = self._make_sid_slug(
            resolved_path, extra_strip={"/": "", "*": "All"}
        )

        # Use CDK's StringParameter to produce a CF token resolved at deploy time
        # This avoids live AWS calls during synth and handles first-deploy gracefully
        ssm_value = aws_cdk.aws_ssm.StringParameter.value_for_string_parameter(
            self.scope, resolved_path
        )
        resources = [ssm_value]

        description = f"{details['description']} via SSM: {resolved_path}"
        nag_reason = (
            f"Lambda invoke scoped to SSM-resolved ARN at deploy time: "
            f"{resolved_path}"
        )

        return {
            "name": "Lambda",
            "description": description,
            "sid": f"{details['sid']}Ssm{path_slug}",
            "actions": details["actions"],
            "resources": resources,
            "nag": {
                "id": "AwsSolutions-IAM5",
                "reason": nag_reason,
                "resources": [f"Resource::<{resolved_path}>"],
            },
        }

    def get_permission_details(self, permission: str | dict) -> dict:
        """Returns the details of a specific permission.

        Supported formats (in order of preference):

        1. **Structured** (preferred)::

            {"dynamodb": "read",  "table":  "my-table-name"}
            {"s3":       "write", "bucket": "my-bucket-name"}

        2. **Simple string** (for permissions without a resource target)::

            "cognito_admin"
            "parameter_store_read"

        3. **Inline IAM** (for custom one-off policies)::

            {"name": "Custom", "sid": "X", "actions": [...], "resources": [...]}
        """
        # --- String permissions ---
        if isinstance(permission, str):
            # DynamoDB / S3 string shorthands expand to the same structured
            # permission the dict form produces, resolving the table/bucket via
            # ResourceResolver (SSM auto-import first, then an env var). These
            # strings were dropped silently by the 9d158d68 refactor; re-adding
            # the expansion here restores backward compatibility for every
            # downstream repo using the string form.
            resource_backed = self._get_resource_string_permission(permission)
            if resource_backed is not None:
                return resource_backed

            simple_permissions = {
                "parameter_store_read": self.__get_parameter_store_read_permissions(),
                "cognito_user_pool_read": {
                    "name": "Cognito",
                    "description": "Cognito User Pool Access",
                    "sid": "CognitoUserPoolAccess",
                    "actions": ["cognito-idp:ListUserPools"],
                    "resources": ["*"],
                },
                "cognito_user_pool_client_read": {
                    "name": "Cognito",
                    "description": "Cognito User Pool Client Access",
                    "sid": "CognitoUserPoolClientAccess",
                    "actions": ["cognito-idp:ListUserPoolClients"],
                    "resources": ["*"],
                },
                "cognito_user_pool_group_read": {
                    "name": "Cognito",
                    "description": "Cognito User Pool Group Access",
                    "sid": "CognitoUserPoolGroupAccess",
                    "actions": ["cognito-idp:ListGroups"],
                    "resources": ["*"],
                },
                "cognito_admin": {
                    "name": "Cognito",
                    "description": "Cognito Admin Access",
                    "sid": "CognitoAdminAccess",
                    "actions": ["cognito-idp:*"],
                    "resources": ["*"],
                    "nag": {
                        "id": "AwsSolutions-IAM5",
                        "reason": "Wildcard permission for cognito access.",
                        "resources": ["Resource::*", "Action::cognito-idp:*"],
                    },
                },
            }
            return simple_permissions.get(permission, {})

        # --- Dict permissions ---
        if isinstance(permission, dict):
            details = self._get_dict_permission_details(permission)
            conditions = permission.get("conditions")
            if details and conditions:
                details = {**details, "conditions": self._validate_conditions(conditions)}
                if details.get("sid"):
                    # Distinct SID so a conditional grant never collides with an
                    # unconditional one on the same resource.
                    details["sid"] = details["sid"] + hashlib.sha1(
                        json.dumps(conditions, sort_keys=True).encode()
                    ).hexdigest()[:8]
            return details
        return {}

    @staticmethod
    def _validate_conditions(conditions: Any) -> Dict[str, Dict[str, Any]]:
        """IAM condition block: ``{"StringLike": {"s3:prefix": ["a/*", "b/*"]}}``."""
        if not isinstance(conditions, dict) or not conditions:
            raise ValueError(f"Permission 'conditions' must be a non-empty object: {conditions}")
        for operator, keys in conditions.items():
            if not isinstance(keys, dict) or not keys:
                raise ValueError(
                    f"Condition operator '{operator}' needs an object of "
                    f"condition keys to values: {conditions}"
                )
        return conditions

    def _get_dict_permission_details(self, permission: dict) -> dict:
        """Details for a dict permission (structured or legacy)."""
        if isinstance(permission, dict):
            # Structured format: {"dynamodb": "read", "table": "..."}
            structured = self._get_structured_permission(permission)
            if structured:
                return structured
            # If it's a known structured format (has dynamodb/s3/lambda/events key)
            # but returned None (e.g., empty table), skip it entirely
            known_structured_keys = {
                "dynamodb",
                "s3",
                "lambda",
                "events",
                "parameter_store",
                "cognito-idp",
                "sqs",
            }
            if known_structured_keys & permission.keys():
                return {}
            # Inline IAM format: {"actions": [...], "resources": [...]}
            return self.get_permission_details_from_dict(permission)

        return {}

    # Map each resource-backed permission STRING to the structured dict it is
    # shorthand for. The table/bucket value is a RESOLVER identifier (env var
    # name / SSM lookup key), resolved at synth via ResourceResolver — never a
    # live AWS call. ``kind`` picks the resolver (table vs bucket); ``env`` is
    # the environment-variable fallback name the resolver reads.
    _RESOURCE_STRING_PERMISSIONS: Dict[str, Dict[str, str]] = {
        # DynamoDB — application (single) table
        "dynamodb_read": {
            "service": "dynamodb",
            "action": "read",
            "kind": "table",
            "env": "APP_TABLE_NAME",
        },
        "dynamodb_write": {
            "service": "dynamodb",
            "action": "write",
            "kind": "table",
            "env": "APP_TABLE_NAME",
        },
        "dynamodb_delete": {
            "service": "dynamodb",
            "action": "delete",
            "kind": "table",
            "env": "APP_TABLE_NAME",
        },
        "dynamodb_app_read": {
            "service": "dynamodb",
            "action": "read",
            "kind": "table",
            "env": "APP_TABLE_NAME",
        },
        "dynamodb_app_write": {
            "service": "dynamodb",
            "action": "write",
            "kind": "table",
            "env": "APP_TABLE_NAME",
        },
        "dynamodb_app_delete": {
            "service": "dynamodb",
            "action": "delete",
            "kind": "table",
            "env": "APP_TABLE_NAME",
        },
        # DynamoDB — transient table
        "dynamodb_read_transient": {
            "service": "dynamodb",
            "action": "read",
            "kind": "table",
            "env": "TRANSIENT_TABLE_NAME",
        },
        "dynamodb_write_transient": {
            "service": "dynamodb",
            "action": "write",
            "kind": "table",
            "env": "TRANSIENT_TABLE_NAME",
        },
        # S3 — workload bucket
        "s3_read_workload": {
            "service": "s3",
            "action": "read",
            "kind": "bucket",
            "env": "WORKLOAD_BUCKET_NAME",
        },
        "s3_write_workload": {
            "service": "s3",
            "action": "write",
            "kind": "bucket",
            "env": "WORKLOAD_BUCKET_NAME",
        },
        "s3_delete_workload": {
            "service": "s3",
            "action": "delete",
            "kind": "bucket",
            "env": "WORKLOAD_BUCKET_NAME",
        },
        # S3 — transient bucket
        "s3_read_transient": {
            "service": "s3",
            "action": "read",
            "kind": "bucket",
            "env": "TRANSIENT_BUCKET_NAME",
        },
        "s3_write_transient": {
            "service": "s3",
            "action": "write",
            "kind": "bucket",
            "env": "TRANSIENT_BUCKET_NAME",
        },
        # S3 — upload bucket
        "s3_read_upload": {
            "service": "s3",
            "action": "read",
            "kind": "bucket",
            "env": "UPLOAD_BUCKET_NAME",
        },
        "s3_write_upload": {
            "service": "s3",
            "action": "write",
            "kind": "bucket",
            "env": "UPLOAD_BUCKET_NAME",
        },
        "s3_read_upload_v3": {
            "service": "s3",
            "action": "read",
            "kind": "bucket",
            "env": "UPLOAD_BUCKET_NAME_V3",
        },
        "s3_write_upload_v3": {
            "service": "s3",
            "action": "write",
            "kind": "bucket",
            "env": "UPLOAD_BUCKET_NAME_V3",
        },
    }

    def _get_resource_string_permission(self, permission: str) -> dict | None:
        """Expand a resource-backed permission STRING into a structured policy.

        Handles the DynamoDB/S3 string shorthands (``dynamodb_read``,
        ``s3_write_workload``, ...) by resolving the target table/bucket name
        via :class:`ResourceResolver` and delegating to
        :meth:`_get_structured_permission` so the string path and the dict path
        converge on the exact same ARN/action construction.

        Returns:
            The structured permission dict on success.

            ``None`` if ``permission`` is not a resource-backed string (the
            caller then tries the simple-string / inline paths).

        Raises:
            ValueError: If this IS a known resource-backed string but the
                table/bucket name cannot be resolved. We fail LOUDLY here —
                the pre-9d158d68 builders raised the same way — because a
                validated-but-dropped permission silently removes an IAM grant
                and causes runtime AccessDenied. (Contrast the structured DICT
                form with an empty table/bucket, which is intentionally an
                optional-feature skip handled in ``_get_structured_permission``.)
        """
        spec = self._RESOURCE_STRING_PERMISSIONS.get(permission)
        if spec is None:
            return None

        resolver = self._get_resource_resolver()
        if spec["kind"] == "table":
            resource_name = resolver.get_table_name(spec["env"])
            resource_key = "table"
        else:
            resource_name = resolver.get_bucket_name(spec["env"])
            resource_key = "bucket"

        if not resource_name:
            raise ValueError(
                f"Permission '{permission}' resolved to no IAM statement — the "
                f"{spec['kind']} name could not be resolved. Set the "
                f"'{spec['env']}' environment variable (or configure the "
                f"corresponding SSM auto-import) at synth time, or use the "
                f"structured form "
                f"{{'{spec['service']}': '{spec['action']}', "
                f"'{resource_key}': '<name>'}} with an explicit value."
            )

        structured = self._get_structured_permission(
            {spec["service"]: spec["action"], resource_key: resource_name}
        )
        if not structured or "actions" not in structured:
            # A known string that still produced nothing (should not happen once
            # the name resolved) — fail loudly rather than silently dropping it.
            raise ValueError(
                f"Permission '{permission}' resolved to no IAM statement even "
                f"though the {spec['kind']} name '{resource_name}' was found. "
                f"This indicates an internal expansion error."
            )
        return structured

    @staticmethod
    def _s3_prefixes(permission: dict) -> list[str]:
        """The ``prefix`` of an S3 permission as a list (empty when not given).

        ``prefix`` is a key prefix such as ``"public/"`` or a list of them. It
        must be relative: no leading ``/`` and no ``*``.
        """
        raw = permission.get("prefix")
        if raw in (None, "", []):
            return []
        prefixes = [raw] if isinstance(raw, str) else list(raw)
        for prefix in prefixes:
            if not isinstance(prefix, str) or not prefix.strip():
                raise ValueError(f"S3 permission prefix must be text: {permission}")
            if prefix.startswith("/") or "*" in prefix:
                raise ValueError(
                    f"S3 permission prefix must be relative and without '*' "
                    f"(for example 'public/'): {permission}"
                )
        return prefixes

    def _get_structured_permission(self, permission: dict) -> dict | None:
        """Handle structured permission format.

        Supported formats::

            {"dynamodb": "read",  "table":  "my-table-name"}
            {"dynamodb": "write", "table":  "{{DYNAMODB_APP_TABLE_NAME}}"}
            {"dynamodb": "delete","table":  "my-table-name"}
            {"s3":       "read",  "bucket": "my-bucket-name"}
            {"s3":       "write", "bucket": "{{S3_WORKLOAD_BUCKET_NAME}}"}
            {"s3":       "delete","bucket": "my-bucket-name"}
            {"s3":       "write", "bucket": "my-bucket", "prefix": "public/"}
            {"cloudfront": "invalidate", "distribution": "*"}
            {"lambda":   "invoke","function": "*"}
            {"events":   "read"}
            {"events":   "manage"}

        Returns None if the dict doesn't match a structured format.
        """
        # DynamoDB structured permissions
        if "dynamodb" in permission:
            action = permission["dynamodb"]
            table = permission.get("table", "")
            if not table:
                print(
                    f"WARNING: Skipping DynamoDB permission with empty 'table' field: {permission}. "
                    f"This is expected for optional features (e.g., legacy systems) "
                    f"not configured in this environment."
                )
                return None

            action_map = {
                "read": {
                    "actions": [
                        "dynamodb:GetItem",
                        "dynamodb:Scan",
                        "dynamodb:Query",
                        "dynamodb:BatchGetItem",
                    ],
                    "sid": "DynamoDbRead",
                    "description": "DynamoDB Read",
                },
                "write": {
                    "actions": [
                        "dynamodb:BatchWriteItem",
                        "dynamodb:PutItem",
                        "dynamodb:UpdateItem",
                    ],
                    "sid": "DynamoDbWrite",
                    "description": "DynamoDB Write",
                },
                "delete": {
                    "actions": ["dynamodb:DeleteItem"],
                    "sid": "DynamoDbDelete",
                    "description": "DynamoDB Delete",
                },
            }

            if action not in action_map:
                raise ValueError(
                    f"Unknown DynamoDB action '{action}'. Valid: {list(action_map.keys())}"
                )

            # Make SID unique per table to avoid collisions
            table_slug = self._make_sid_slug(table)
            details = action_map[action]
            return self._dynamodb_permissions(
                table_name=table,
                actions=details["actions"],
                sid=f"{details['sid']}{table_slug}",
                description=f"{details['description']} on {table}",
            )

        # S3 structured permissions
        if "s3" in permission:
            action = permission["s3"]
            bucket = permission.get("bucket", "")
            if not bucket:
                print(
                    f"WARNING: Skipping S3 permission with empty 'bucket' field: {permission}. "
                    f"This is expected for optional features (e.g., legacy systems) "
                    f"not configured in this environment."
                )
                return None

            prefixes = self._s3_prefixes(permission)
            bucket_slug = self._make_sid_slug(bucket)
            # A prefix-scoped grant gets its own SID so it never collides with an
            # unscoped (or differently scoped) grant on the same bucket.
            prefix_slug = self._make_sid_slug("/".join(prefixes)) if prefixes else ""
            slug = f"{bucket_slug}{prefix_slug}"
            if action == "read":
                return self.__s3_read_permissions(
                    bucket, sid=f"S3Read{slug}", prefixes=prefixes
                )
            elif action == "write":
                return self.__s3_write_permissions(
                    bucket, sid=f"S3Write{slug}", prefixes=prefixes
                )
            elif action == "delete":
                return self.__s3_delete_permissions(
                    bucket, sid=f"S3Delete{slug}", prefixes=prefixes
                )
            elif action == "list":
                return self.__s3_list_permissions(bucket, sid=f"S3List{slug}")
            else:
                raise ValueError(
                    f"Unknown S3 action '{action}'. Valid: read, write, delete, list"
                )

        # CloudFront structured permissions
        if "cloudfront" in permission:
            action = permission["cloudfront"]
            if action != "invalidate":
                raise ValueError(
                    f"Unknown cloudfront action '{action}'. Valid: invalidate"
                )
            distribution = permission.get("distribution", "*")
            resolver = self._get_resource_resolver()
            account = resolver.get_aws_account()
            # CloudFront is a global service: the ARN has no region.
            arn = f"arn:aws:cloudfront::{account}:distribution/{distribution}"
            dist_slug = (
                "All" if distribution == "*" else self._make_sid_slug(distribution)
            )
            return {
                "name": "CloudFront",
                "description": f"CloudFront cache invalidation: {distribution}",
                "sid": f"CloudFrontInvalidate{dist_slug}",
                "actions": ["cloudfront:CreateInvalidation"],
                "resources": [arn],
                "nag": {
                    "id": "AwsSolutions-IAM5",
                    "reason": f"CloudFront invalidation for distribution: {distribution}",
                    "resources": [f"Resource::{arn}"],
                },
            }
        # Parameter Store structured permissions
        if "parameter_store" in permission:
            action = permission["parameter_store"]
            path = permission.get("path", "")
            if not path:
                raise ValueError(
                    f"Structured parameter_store permission requires 'path' field: {permission}"
                )

            resolver = self._get_resource_resolver()
            region = resolver.get_aws_region()
            account = resolver.get_aws_account()

            # Build ARN — path can include wildcards like /my-app/dev/cognito/*
            param_arn = f"arn:aws:ssm:{region}:{account}:parameter{path}"

            path_slug = self._make_sid_slug(path, extra_strip={"/": "", "*": "All"})

            if action == "read":
                return {
                    "name": "SSM",
                    "description": f"Parameter Store Read: {path}",
                    "sid": f"SSMRead{path_slug}",
                    "actions": [
                        "ssm:GetParameter",
                        "ssm:GetParameters",
                        "ssm:GetParametersByPath",
                    ],
                    "resources": [param_arn],
                    "nag": {
                        "id": "AwsSolutions-IAM5",
                        "reason": f"Scoped SSM read for path: {path}",
                        "resources": [f"Resource::{param_arn}"],
                    },
                }
            else:
                raise ValueError(
                    f"Unknown parameter_store action '{action}'. Valid: read"
                )

        # Lambda structured permissions
        if "lambda" in permission:
            action = permission["lambda"]

            # ssm_arn takes precedence over function
            ssm_arn_path = permission.get("ssm_arn")
            if ssm_arn_path:
                return self._resolve_ssm_arn_permission(action, ssm_arn_path)

            function = permission.get("function", "*")

            resolver = self._get_resource_resolver()
            region = resolver.get_aws_region()
            account = resolver.get_aws_account()

            action_map = {
                "invoke": {
                    "actions": ["lambda:InvokeFunction"],
                    "sid": "LambdaInvoke",
                    "description": "Lambda Invoke",
                },
            }

            if action not in action_map:
                raise ValueError(
                    f"Unknown lambda action '{action}'. Valid: {list(action_map.keys())}"
                )

            details = action_map[action]

            if function == "*":
                resources = ["*"]
                fn_slug = "All"
            else:
                fn_arn = f"arn:aws:lambda:{region}:{account}:function:{function}"
                resources = [fn_arn]
                fn_slug = self._make_sid_slug(function)

            return {
                "name": "Lambda",
                "description": f"{details['description']}: {function}",
                "sid": f"{details['sid']}{fn_slug}",
                "actions": details["actions"],
                "resources": resources,
                "nag": {
                    "id": "AwsSolutions-IAM5",
                    "reason": f"Lambda {action} permission for function: {function}",
                    "resources": [f"Resource::{r}" for r in resources],
                },
            }

        # Cognito IDP structured permissions
        if "cognito-idp" in permission:
            action = permission["cognito-idp"]
            user_pool = permission.get("user_pool", "")
            user_pool_arn = permission.get("user_pool_arn", "")
            ssm_path = permission.get("ssm_path", "")

            action_map = {
                "admin": {
                    "actions": ["cognito-idp:*"],
                    "sid": "CognitoIdpAdmin",
                    "description": "Cognito IDP Admin",
                },
                "full": {
                    "actions": ["cognito-idp:*"],
                    "sid": "CognitoIdpFull",
                    "description": "Cognito IDP Full Access",
                },
                "read": {
                    "actions": [
                        "cognito-idp:ListUsers",
                        "cognito-idp:AdminGetUser",
                        "cognito-idp:ListGroups",
                        "cognito-idp:ListUserPools",
                        "cognito-idp:ListUserPoolClients",
                        "cognito-idp:DescribeUserPool",
                    ],
                    "sid": "CognitoIdpRead",
                    "description": "Cognito IDP Read",
                },
            }

            if action not in action_map:
                raise ValueError(
                    f"Unknown cognito-idp action '{action}'. Valid: {list(action_map.keys())}"
                )

            details = action_map[action]

            # Determine resources — priority: user_pool_arn > ssm_path > user_pool (ID) > wildcard
            if user_pool_arn:
                resources = [user_pool_arn]
            elif ssm_path:
                # Resolve ARN from SSM at synth time
                try:
                    ssm_value = aws_cdk.aws_ssm.StringParameter.value_from_lookup(
                        self.scope, ssm_path
                    )
                    resources = [ssm_value]
                except Exception:
                    # SSM lookup failed (first synth or parameter doesn't exist yet)
                    # Fall back to wildcard
                    resources = ["*"]
            elif user_pool:
                # Build ARN from pool ID
                resolver = self._get_resource_resolver()
                region = resolver.get_aws_region()
                account = resolver.get_aws_account()
                resources = [
                    f"arn:aws:cognito-idp:{region}:{account}:userpool/{user_pool}"
                ]
            else:
                # No pool specified — wildcard
                resources = ["*"]

            pool_slug = self._make_sid_slug(
                user_pool_arn or ssm_path or user_pool or "all"
            )

            return {
                "name": "CognitoIDP",
                "description": f"{details['description']}: {user_pool_arn or ssm_path or user_pool or '*'}",
                "sid": f"{details['sid']}{pool_slug}",
                "actions": details["actions"],
                "resources": resources,
                "nag": {
                    "id": "AwsSolutions-IAM5",
                    "reason": f"Cognito IDP {action} permission for user pool management.",
                    "resources": [f"Resource::{r}" for r in resources]
                    + (
                        ["Action::cognito-idp:*"] if action in ("admin", "full") else []
                    ),
                },
            }

        # EventBridge structured permissions
        if "events" in permission:
            action = permission["events"]

            action_map = {
                "read": {
                    "actions": [
                        "events:DescribeRule",
                        "events:ListRules",
                        "events:ListTargetsByRule",
                    ],
                    "sid": "EventBridgeRead",
                    "description": "EventBridge Read",
                },
                "manage": {
                    "actions": [
                        "events:DescribeRule",
                        "events:EnableRule",
                        "events:DisableRule",
                        "events:ListRules",
                        "events:ListTargetsByRule",
                    ],
                    "sid": "EventBridgeManage",
                    "description": "EventBridge Manage",
                },
            }

            if action not in action_map:
                raise ValueError(
                    f"Unknown events action '{action}'. Valid: {list(action_map.keys())}"
                )

            details = action_map[action]
            return {
                "name": "EventBridge",
                "description": details["description"],
                "sid": details["sid"],
                "actions": details["actions"],
                "resources": ["*"],
                "nag": {
                    "id": "AwsSolutions-IAM5",
                    "reason": f"EventBridge {action} permission for schedule rules.",
                    "resources": ["Resource::*"],
                },
            }

        # SQS structured permissions
        if "sqs" in permission:
            action = permission["sqs"]
            queue_name = permission.get("queue_name", "")
            queue_ssm_path = permission.get("queue_ssm_path", "")

            if not queue_name and not queue_ssm_path:
                raise ValueError(
                    f"Structured SQS permission requires 'queue_name' or "
                    f"'queue_ssm_path' field: {permission}"
                )

            action_map = {
                "send": {
                    "actions": ["sqs:SendMessage"],
                    "sid": "SqsSend",
                    "description": "SQS Send Message",
                },
            }

            if action not in action_map:
                raise ValueError(
                    f"Unknown SQS action '{action}'. Valid: {list(action_map.keys())}"
                )

            details = action_map[action]

            # Resolve queue ARN
            if queue_ssm_path:
                # Use CDK token — resolved by CloudFormation at deploy time
                queue_arn = aws_cdk.aws_ssm.StringParameter.value_for_string_parameter(
                    self.scope, queue_ssm_path
                )
            else:
                # Construct ARN from queue name + deployment context
                resolver = self._get_resource_resolver()
                region = resolver.get_aws_region()
                account = resolver.get_aws_account()
                queue_arn = f"arn:aws:sqs:{region}:{account}:{queue_name}"

            resources = [queue_arn]
            queue_slug = self._make_sid_slug(queue_name or queue_ssm_path)

            return {
                "name": "SQS",
                "description": f"{details['description']}: {queue_name or queue_ssm_path}",
                "sid": f"{details['sid']}{queue_slug}",
                "actions": details["actions"],
                "resources": resources,
                "nag": {
                    "id": "AwsSolutions-IAM5",
                    "reason": f"SQS {action} permission for queue: {queue_name or queue_ssm_path}",
                    "resources": [f"Resource::{r}" for r in resources],
                },
            }

        return None

    def _dynamodb_permissions(
        self,
        table_name: str,
        actions: list[str],
        sid: str,
        description: str,
    ) -> dict:
        """Build a DynamoDB permission dict for a given table and action set."""
        resolver = self._get_resource_resolver()
        region = resolver.get_aws_region()
        account = resolver.get_aws_account()
        table_arn = f"arn:aws:dynamodb:{region}:{account}:table/{table_name}"
        index_arn = f"arn:aws:dynamodb:{region}:{account}:table/{table_name}/index/*"

        return {
            "name": "DynamoDB",
            "description": description,
            "sid": sid,
            "actions": actions,
            "resources": [table_arn, index_arn],
            "nag": {
                "id": "AwsSolutions-IAM5",
                "reason": "Wildcard permission for DynamoDB table indexes.",
                "resources": [f"Resource::{table_arn}", f"Resource::{index_arn}"],
            },
        }

    @staticmethod
    def _s3_object_arns(
        bucket_name: str, prefixes: list[str] | None, default: str = "*"
    ) -> list[str]:
        """Object ARNs for a bucket, limited to ``prefixes`` when given.

        A prefix such as ``public/`` becomes ``arn:aws:s3:::bucket/public/*``.
        Without prefixes the ``default`` pattern is used (``*`` = every object).
        """
        if not prefixes:
            return [f"arn:aws:s3:::{bucket_name}/{default}"]
        return [f"arn:aws:s3:::{bucket_name}/{prefix}*" for prefix in prefixes]

    def __s3_list_permissions(
        self, bucket_name: str, sid: str | None = None
    ) -> Dict[str, Any]:
        """``s3:ListBucket`` on the bucket only. Add a ``conditions`` entry
        (``s3:prefix`` StringLike) on the permission to limit what can be listed."""
        policy: Dict[str, Any] = {
            "name": "S3",
            "description": "S3 List",
            "actions": ["s3:ListBucket"],
            "resources": [f"arn:aws:s3:::{bucket_name}"],
        }
        if sid:
            policy["sid"] = sid
        return policy

    def __s3_read_permissions(
        self,
        bucket_name: str,
        sid: str | None = None,
        prefixes: list[str] | None = None,
    ) -> Dict[str, Any]:
        resources = [
            f"arn:aws:s3:::{bucket_name}",
            *self._s3_object_arns(bucket_name, prefixes),
        ]
        policy = {
            "name": "S3",
            "description": "S3 Read",
            "actions": ["s3:GetObject", "s3:ListBucket"],
            "resources": resources,
            "nag": {
                "id": "AwsSolutions-IAM5",
                "reason": "This wildcard permission is necessary for our use case with bucket access.",
                "resources": [f"Resource::{r}" for r in resources],
            },
        }
        if sid:
            policy["sid"] = sid
        return policy

    def __s3_delete_permissions(
        self,
        bucket_name: str,
        sid: str | None = None,
        prefixes: list[str] | None = None,
    ) -> Dict[str, Any]:
        # Without a prefix, deletes stay restricted to .png files (the long-standing
        # default). With a prefix, any object under that prefix can be deleted, which
        # is an explicit, scoped opt-in.
        resources = self._s3_object_arns(bucket_name, prefixes, default="*.png")
        policy = {
            "name": "S3",
            "description": (
                f"S3 Delete under {', '.join(prefixes)}"
                if prefixes
                else "S3 Delete. Restricting to just .png files"
            ),
            "actions": [
                "s3:DeleteObject",
                "s3:GetBucketLocation",
            ],
            "resources": resources,
            "nag": {
                "id": "AwsSolutions-IAM5",
                "reason": "This wildcard permission is necessary for our use case with bucket access.",
                "resources": [f"Resource::{r}" for r in resources],
            },
        }
        if sid:
            policy["sid"] = sid
        return policy

    def __s3_write_permissions(
        self,
        bucket_name: str,
        sid: str | None = None,
        prefixes: list[str] | None = None,
    ) -> Dict[str, Any]:
        resources = [
            f"arn:aws:s3:::{bucket_name}",
            *self._s3_object_arns(bucket_name, prefixes),
        ]
        policy = {
            "name": "S3",
            "description": "S3 Write",
            "actions": [
                "s3:PutObject",
                "s3:PutObjectAcl",
                "s3:PutObjectTagging",
                "s3:ListBucketMultipartUploads",
                "s3:AbortMultipartUpload",
                "s3:ListMultipartUploadParts",
                "s3:GetBucketLocation",
            ],
            "resources": resources,
            "nag": {
                "id": "AwsSolutions-IAM5",
                "reason": "This wildcard permission is necessary for our use case with bucket access.",
                "resources": [f"Resource::{r}" for r in resources],
            },
        }
        if sid:
            policy["sid"] = sid
        return policy

    def __get_parameter_store_read_permissions(self) -> dict:
        """Returns the necessary permissions for the parameter store"""

        permission: Dict[str, Any] = {
            "name": "ssm",
            "description": "Parameter Store Read",
            "sid": "ParameterStoreRead",
            "actions": [
                "ssm:GetParameter",
                "ssm:GetParameters",
                "ssm:GetParametersByPath",
                "ssm:DescribeParameters",
            ],
            "resources": ["*"],
            "nag": {
                "id": "AwsSolutions-IAM5",
                "reason": "SSM parameter store read requires wildcard to discover parameters by path.",
                "resources": ["Resource::*"],
            },
        }

        return permission

    def get_permission_details_from_dict(self, permission: dict) -> dict:
        """Returns the details of a specific permission"""

        resources = permission.get("resources", [])
        actions = permission.get("actions", [])

        if "lambda:InvokeFunction" in actions:
            tmp = []
            for resource in resources:
                function_name = self.deployment.build_resource_name(
                    resource, ResourceTypes.LAMBDA_FUNCTION
                )
                tmp.append(
                    f"arn:aws:lambda:{self.deployment.region}:{self.deployment.account}:function:{function_name}"
                )

            resources = tmp

        permission_details = {
            "name": permission.get("name"),
            "description": permission.get("description"),
            "sid": permission.get("sid"),
            "actions": actions,
            "resources": resources,
            "nag": permission.get("nag"),
        }

        return permission_details
